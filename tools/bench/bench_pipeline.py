"""Per-stage CPU benchmark of the FoxDash telemetry pipeline from a raw capture.

Usage::

    python tools/bench/bench_pipeline.py CAPTURE.csv [--polls N] [--repeat R] [--json OUT]

Stages (all on recorded ELM text, no hardware):

* ``reader``  – ISO-TP reassembly + PSA decode (``PsaObdReader._poll_once``)
* ``log_poll`` – raw/decoded/unknown/change CSV logging of that poll
* ``engine``  – ``CalibratedTelemetryEngine.process``
* ``publish`` – ambient merge + state-store publish + UI CSV row
* ``led``     – one 50 Hz LED worker tick (mapper render + output easing)

Numbers are desktop measurements. They show relative cost and the effect of a
change on comparable input; they are *not* Raspberry Pi Zero 2 W timings.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from raw_capture import RecordedElm, load_polls, recorded_reader  # noqa: E402

from foxdash_lite import telemetry_logger as logger_module  # noqa: E402
from foxdash_lite.led_app import LedApp  # noqa: E402
from foxdash_lite.state_store import DashboardStateStore  # noqa: E402
from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine  # noqa: E402
from foxdash_lite.telemetry_logger import TelemetryLogger  # noqa: E402


def _summary(samples_ns: list[int]) -> dict[str, float]:
    us = sorted(value / 1000.0 for value in samples_ns)
    return {
        "mean_us": statistics.fmean(us),
        "median_us": us[len(us) // 2],
        "p95_us": us[min(len(us) - 1, int(len(us) * 0.95))],
        "calls": len(us),
    }


def run_once(polls, *, led_ticks_per_poll: int) -> dict[str, object]:
    timings: dict[str, list[int]] = {k: [] for k in ("reader", "log_poll", "engine", "publish", "led")}
    counters = {"rows": 0, "fsync": 0}
    original_fsync = logger_module.os.fsync
    original_write = TelemetryLogger._write

    def counting_fsync(fd):
        counters["fsync"] += 1
        return original_fsync(fd)

    def counting_write(self, key, row):
        counters["rows"] += 1
        return original_write(self, key, row)

    logger_module.os.fsync = counting_fsync  # type: ignore[assignment]
    TelemetryLogger._write = counting_write  # type: ignore[method-assign]
    try:
        with tempfile.TemporaryDirectory(prefix="foxdash-bench-") as tmp:
            logger = TelemetryLogger(tmp)
            logger.start(source_name="bench", session_id="S00000001-20260101_000000-bench00")
            if logger._cleanup_thread is not None:
                logger._cleanup_thread.join()
            engine = CalibratedTelemetryEngine(session_id="bench")
            store = DashboardStateStore(source_name="bench")
            led = LedApp(store)
            elm = RecordedElm()
            reader = recorded_reader(elm)
            clock = 0.0
            cpu_start = time.process_time()
            wall_start = time.perf_counter()
            for poll in polls:
                elm.begin_poll(poll)
                t0 = time.perf_counter_ns()
                result = reader._poll_once()
                t1 = time.perf_counter_ns()
                logger.log_poll_result(result)
                t2 = time.perf_counter_ns()
                clock += 0.25
                snapshot = None
                if result.canonical:
                    snapshot = engine.process(
                        result.canonical, timestamp=result.timestamp, sample=result.sample,
                        obd_connection="live", adapter_state="bench", poll_health=result.poll_health,
                        poll_ok=result.poll_ok, source_time_s=clock,
                    )
                t3 = time.perf_counter_ns()
                if snapshot is not None:
                    environment = store.latest().environment
                    snapshot = replace(
                        snapshot,
                        ambientLuxRaw=environment.ambient_lux_raw,
                        ambientLuxFiltered=environment.ambient_lux_filtered,
                        ambientLightSensorOk=environment.sensor_ok,
                        ambientLightState=environment.light_state,
                    )
                    store.publish_telemetry(snapshot, source_name="live")
                    logger.log_snapshot(snapshot)
                t4 = time.perf_counter_ns()
                timings["reader"].append(t1 - t0)
                timings["log_poll"].append(t2 - t1)
                timings["engine"].append(t3 - t2)
                timings["publish"].append(t4 - t3)
                for _ in range(led_ticks_per_poll):
                    l0 = time.perf_counter_ns()
                    state = store.latest()
                    # Use the worker's own per-state cache where it exists.
                    target = led._target_for(state) if hasattr(led, "_target_for") else led._mapper.render(state, now=clock)
                    led._animate_toward(target, 0.02)
                    timings["led"].append(time.perf_counter_ns() - l0)
            cpu = time.process_time() - cpu_start
            wall = time.perf_counter() - wall_start
            logger.close()
            sizes = {path.name.split("_2")[0].split("_S0")[0]: path.stat().st_size for path in Path(tmp).iterdir() if path.is_file()}
    finally:
        logger_module.os.fsync = original_fsync  # type: ignore[assignment]
        TelemetryLogger._write = original_write  # type: ignore[method-assign]
    return {
        "stages": {name: _summary(values) for name, values in timings.items() if values},
        "polls": len(polls),
        "cpu_s": cpu,
        "wall_s": wall,
        "rows_written": counters["rows"],
        "rows_per_poll": counters["rows"] / max(1, len(polls)),
        "fsync_per_poll": counters["fsync"] / max(1, len(polls)),
        "log_bytes": sizes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("capture")
    parser.add_argument("--polls", type=int, default=1500)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--led-ticks-per-poll", type=int, default=12, help="50 Hz LED ticks per poll interval")
    parser.add_argument("--json", default=None)
    args = parser.parse_args()

    polls = load_polls(args.capture, args.polls)
    runs = [run_once(polls, led_ticks_per_poll=args.led_ticks_per_poll) for _ in range(args.repeat)]
    best = min(runs, key=lambda run: run["cpu_s"])
    report = {
        "capture": Path(args.capture).name,
        "host": {"python": sys.version.split()[0], "platform": platform.platform(), "cpu": platform.processor(), "cores": os.cpu_count()},
        "repeat": args.repeat,
        "cpu_s_per_run": [round(run["cpu_s"], 4) for run in runs],
        "best": best,
    }
    print(json.dumps(report, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
