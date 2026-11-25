"""Headless dashboard render benchmark and render-equivalence recorder.

Usage::

    python tools/bench/bench_ui.py CAPTURE.csv [--polls N] [--ticks-per-poll K]
        [--mode measure|hash] [--out FILE]

The raw capture is decoded and scored through the real pipeline, then the
resulting snapshots are published into a headless ``FoxDashApp`` driven tick
by tick, exactly like the 10 Hz ``set_interval`` would. Time is faked so the
pulse/breathing colours and bar easing are deterministic.

``measure`` reports main-thread CPU per tick (refresh + Textual compositing).
``hash`` writes one SHA-256 per tick of the exported screen, so two builds can
be compared frame by frame (render equivalence).

Desktop timings are relative evidence only, not Raspberry Pi measurements.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from raw_capture import RecordedElm, load_polls, recorded_reader  # noqa: E402

import foxdash_lite.app as app_module  # noqa: E402
from foxdash_lite.app import FoxDashApp  # noqa: E402
from foxdash_lite.state_store import DashboardStateStore  # noqa: E402
from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine  # noqa: E402


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name):  # perf_counter, sleep, ... from the real module
        return getattr(time, name)


def build_snapshots(capture: str, polls: int):
    elm = RecordedElm()
    reader = recorded_reader(elm)
    engine = CalibratedTelemetryEngine(session_id="bench")
    snapshots = []
    for index, poll in enumerate(load_polls(capture, polls)):
        elm.begin_poll(poll)
        result = reader._poll_once()
        if not result.canonical:
            continue
        snapshots.append(engine.process(
            result.canonical, timestamp=result.timestamp, sample=result.sample,
            obd_connection="live", adapter_state="USB/recorded", poll_health=result.poll_health,
            poll_ok=result.poll_ok, source_time_s=index * 0.75,
        ))
    return snapshots


class BenchApp(FoxDashApp):
    CSS_PATH = str(Path(app_module.__file__).with_name("theme.tcss"))

    def set_interval(self, *args, **kwargs):  # ticks are driven by hand
        return None


def _instrument(timings: dict[str, float]):
    """Accumulate wall time spent in refresh_dashboard and screen compositing.

    Both run synchronously on the UI thread, so perf_counter around them is
    a fine-grained CPU proxy (Windows thread_time ticks in 15.6 ms steps).
    """
    from textual._compositor import Compositor
    from textual.visual import Visual

    originals = []

    def wrap(owner, name, bucket):
        original = getattr(owner, name)
        originals.append((owner, name, original))

        def timed(*args, **kwargs):
            start = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                timings[bucket] = timings.get(bucket, 0.0) + time.perf_counter() - start
                timings[bucket + "_calls"] = timings.get(bucket + "_calls", 0) + 1

        setattr(owner, name, staticmethod(timed) if isinstance(owner.__dict__.get(name), staticmethod) else timed)

    wrap(Compositor, "render_update", "composite")
    wrap(Visual, "to_strips", "to_strips")

    def restore():
        for owner, name, original in originals:
            setattr(owner, name, original)

    return restore


async def drive(snapshots, *, ticks_per_poll: int, mode: str, debug: bool, timings: dict[str, float] | None = None):
    clock = FakeClock()
    real_time = app_module.time
    app_module.time = clock  # type: ignore[assignment]
    store = DashboardStateStore(source_name="live")
    app = BenchApp(state_store=store, refresh_hz=10.0)
    per_tick_cpu: list[float] = []
    hashes: list[str] = []
    try:
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            if debug:
                app.action_toggle_debug()
            for snapshot in snapshots:
                store.publish_telemetry(snapshot, source_name="live")
                for _ in range(ticks_per_poll):
                    clock.now += 0.1
                    start = time.thread_time()
                    refresh_start = time.perf_counter()
                    app.refresh_dashboard()
                    if timings is not None:
                        timings["refresh"] = timings.get("refresh", 0.0) + time.perf_counter() - refresh_start
                    await pilot.pause()
                    per_tick_cpu.append(time.thread_time() - start)
                    if mode == "hash":
                        svg = app.export_screenshot()
                        hashes.append(hashlib.sha256(svg.encode("utf-8")).hexdigest())
    finally:
        app_module.time = real_time  # type: ignore[assignment]
    return per_tick_cpu, hashes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("capture")
    parser.add_argument("--polls", type=int, default=300)
    parser.add_argument("--ticks-per-poll", type=int, default=7, help="10 Hz ticks per ECU poll (recorded cycle ~0.75 s)")
    parser.add_argument("--mode", choices=("measure", "hash"), default="measure")
    parser.add_argument("--debug", action="store_true", help="Show the debug card while measuring")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    snapshots = build_snapshots(args.capture, args.polls)
    timings: dict[str, float] = {}
    restore = _instrument(timings) if args.mode == "measure" else (lambda: None)
    try:
        cpu, hashes = asyncio.run(drive(snapshots, ticks_per_poll=args.ticks_per_poll, mode=args.mode, debug=args.debug,
                                        timings=timings if args.mode == "measure" else None))
    finally:
        restore()
    ordered = sorted(cpu)
    report = {
        "capture": Path(args.capture).name,
        "snapshots": len(snapshots),
        "ticks": len(cpu),
        "mode": args.mode,
        "cpu_ms_per_tick_mean": 1000.0 * sum(cpu) / max(1, len(cpu)),
        "cpu_ms_per_tick_median": 1000.0 * ordered[len(ordered) // 2] if ordered else None,
        "cpu_ms_per_tick_p95": 1000.0 * ordered[int(len(ordered) * 0.95)] if ordered else None,
    }
    if timings:
        ticks = max(1, len(cpu))
        report["refresh_ms_per_tick"] = 1000.0 * timings.get("refresh", 0.0) / ticks
        report["composite_ms_per_tick"] = 1000.0 * timings.get("composite", 0.0) / ticks
        report["to_strips_ms_per_tick"] = 1000.0 * timings.get("to_strips", 0.0) / ticks
        report["to_strips_calls_per_tick"] = timings.get("to_strips_calls", 0) / ticks
        report["ui_thread_ms_per_tick"] = report["refresh_ms_per_tick"] + report["composite_ms_per_tick"]
    if args.mode == "hash":
        report["frames_sha256"] = hashlib.sha256("".join(hashes).encode()).hexdigest()
    print(json.dumps(report, indent=2))
    if args.out:
        payload = dict(report)
        if args.mode == "hash":
            payload["hashes"] = hashes
        Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
