"""Median ECU poll cycle and response time per raw capture (hardware check H2).

    python tools/ecu/poll_timing.py psa_raw_blocks_*.csv [...]

Cycle = time between the first responses of consecutive polls in one
capture. Standard library only, so it also runs on the Pi.
"""
from __future__ import annotations

import csv
import datetime as dt
import statistics
import sys

csv.field_size_limit(1 << 24)


def main() -> int:
    for path in sys.argv[1:]:
        first: dict[int, float] = {}
        response_ms: list[float] = []
        ok = total = 0
        with open(path, encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("phase") != "poll":
                    continue
                try:
                    sample = int(row["sample"])
                    t = dt.datetime.fromisoformat(row["timestamp"]).timestamp()
                except (KeyError, ValueError):
                    continue
                first.setdefault(sample, t)
                total += 1
                ok += row.get("ok") in {"True", "1", "true"}
                try:
                    response_ms.append(float(row["response_time_ms"]))
                except (KeyError, ValueError):
                    pass
        times = [first[s] for s in sorted(first)]
        cycles = [b - a for a, b in zip(times, times[1:]) if 0 < b - a < 5]
        if not cycles:
            print(f"{path}: no polls")
            continue
        print(f"{path}: polls {len(times)}  cycle median {statistics.median(cycles):.3f} s  "
              f"p90 {statistics.quantiles(cycles, n=10)[-1]:.3f} s  response median {statistics.median(response_ms):.1f} ms  "
              f"ok {100.0 * ok / max(1, total):.1f} %")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
