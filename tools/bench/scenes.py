"""Render dashboard screenshots of representative recorded moments.

    python tools/bench/scenes.py OUT_DIR [--root PACKAGE_ROOT] [--scenes scenes.json]

Without --scenes, representative polls are chosen from recorded journeys and
written to OUT_DIR/scenes.json, so the same moments can then be rendered by
another build (``--root`` pointing at, e.g., a ``git archive`` of bdae72c).

Each scene replays the preceding polls through the real reader and engine
into a headless 100x30 dashboard (the HyperPixel's 800x480 kiosk grid) with a
fake clock, then saves an SVG screenshot. Optional power states exercise the
ignition countdown banner.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("out")
parser.add_argument("--root", default=None, help="Package root to import foxdash_lite from")
parser.add_argument("--scenes", default=None, help="Existing scenes.json to render")
parser.add_argument("--logs", default="backup/FoxDash_Runtime_Refactor/CarOBD/logs")
args = parser.parse_args()

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
if args.root:
    sys.path.insert(0, str(Path(args.root).resolve()))
else:
    sys.path.insert(0, str(REPO))
import foxdash_lite  # noqa: E402  (must be imported before raw_capture)

sys.path.insert(1, str(HERE))
from raw_capture import RecordedElm, load_polls, recorded_reader  # noqa: E402

import foxdash_lite.app as app_module  # noqa: E402
from foxdash_lite.state_store import DashboardStateStore  # noqa: E402
from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine  # noqa: E402

CAPTURES = {
    "regen": "psa_raw_blocks_20260704_030935.csv",
    "cold": "psa_raw_blocks_20260703_193859.csv",
}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def decode_all(path: Path, limit: int):
    elm = RecordedElm()
    reader = recorded_reader(elm)
    results = []
    for poll in load_polls(path, limit):
        elm.begin_poll(poll)
        results.append(reader._poll_once())
    return results


def choose(logs: Path) -> list[dict]:
    """Pick polls by raw decoded values (identical in every build)."""
    scenes: list[dict] = []
    regen = decode_all(logs / CAPTURES["regen"], 7800)

    def v(r, k):
        x = r.canonical.get(k)
        return x if isinstance(x, (int, float)) else None

    def first(pred, start=40):
        for i, r in enumerate(regen):
            if i >= start and r.canonical and pred(r):
                return i
        raise LookupError("no matching poll")

    def boost_lag(r):
        t, m = v(r, "turboTarget"), v(r, "turboMeasured")
        return t is not None and m is not None and t - m > 300

    scenes.append({"name": "cruise", "title": "Steady motorway cruise", "capture": "regen",
                   "index": first(lambda r: (v(r, "speed_mph") or 0) > 95 * 0.621 and 15 <= (v(r, "accelPedal") or 0) <= 45 and (v(r, "injFlow") or 0) > 5)})
    scenes.append({"name": "accel", "title": "Hard acceleration (boost behind request)", "capture": "regen",
                   "index": first(lambda r: (v(r, "accelPedal") or 0) >= 70 and boost_lag(r))})
    scenes.append({"name": "overrun", "title": "Deceleration on fuel cut", "capture": "regen",
                   "index": first(lambda r: (v(r, "speed_mph") or 0) > 25 and (v(r, "injFlow") or 0) == 0 and (v(r, "accelPedal") or 0) == 0)})
    scenes.append({"name": "regen", "title": "Active DPF regeneration", "capture": "regen",
                   "index": first(lambda r: bool(r.canonical.get("activeRegeneration")), start=200) + 60})
    cold = decode_all(logs / CAPTURES["cold"], 400)
    idle = next(i for i, r in enumerate(cold) if i >= 12 and r.canonical and (v(r, "speed_mph") or 0) == 0 and (v(r, "rpm") or 0) > 600)
    scenes.append({"name": "cold_idle", "title": "Cold start, idling", "capture": "cold", "index": idle})
    scenes.append({"name": "unavailable", "title": "21CC8001 not answering (gear/pedal missing)", "capture": "regen",
                   "index": scenes[0]["index"], "drop": ["21CC8001"]})
    scenes.append({"name": "power", "title": "External power lost: shutdown countdown", "capture": "regen",
                   "index": scenes[0]["index"], "power": "pending"})
    return scenes


async def render(scene: dict, logs: Path, out: Path) -> None:
    from foxdash_lite.app import FoxDashApp

    class SceneApp(FoxDashApp):
        CSS_PATH = str(Path(app_module.__file__).with_name("theme.tcss"))

        def set_interval(self, *a, **k):
            return None

    power_status = None
    if scene.get("power"):
        from foxdash_lite.power_manager import PowerState, PowerStatus
        status = PowerStatus(enabled=True, state=PowerState.PENDING, external_power=False, remaining_s=37.0,
                             shutdown_delay_s=60.0, gpio_ok=True, countdown_id=1)
        power_status = lambda: status  # noqa: E731

    path = logs / CAPTURES[scene["capture"]]
    index = scene["index"]
    polls = load_polls(path, index + 1)[max(0, index - 80):index + 1]
    elm = RecordedElm()
    reader = recorded_reader(elm)
    engine = CalibratedTelemetryEngine(session_id="scene")
    clock = Clock()
    real = app_module.time
    app_module.time = clock
    store = DashboardStateStore(source_name="live")
    app = SceneApp(state_store=store, refresh_hz=10.0, power_status=power_status)
    try:
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for n, poll in enumerate(polls):
                last = n == len(polls) - 1
                if last and scene.get("drop"):
                    poll = type(poll)(poll.sample, poll.timestamps, {k: v for k, v in poll.responses.items() if k not in scene["drop"]})
                elm.begin_poll(poll)
                result = reader._poll_once()
                if result.canonical:
                    store.publish_telemetry(engine.process(
                        result.canonical, timestamp=result.timestamp, sample=result.sample, obd_connection="live",
                        adapter_state="USB/recorded", poll_health=result.poll_health, poll_ok=result.poll_ok,
                        source_time_s=n * 0.77), source_name="live")
                for _ in range(8 if last else 3):
                    clock.now += 0.1
                    app.refresh_dashboard()
                    await pilot.pause()
            (out / f"{scene['name']}.svg").write_text(app.export_screenshot(title=scene["title"]), encoding="utf-8")
    finally:
        app_module.time = real


def main() -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    logs = (REPO / args.logs) if not Path(args.logs).is_absolute() else Path(args.logs)
    if args.scenes:
        scenes = json.loads(Path(args.scenes).read_text(encoding="utf-8"))
    else:
        scenes = choose(logs)
        (out / "scenes.json").write_text(json.dumps(scenes, indent=1), encoding="utf-8")
    for scene in scenes:
        asyncio.run(render(scene, logs, out))
        print("rendered", scene["name"], scene["index"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
