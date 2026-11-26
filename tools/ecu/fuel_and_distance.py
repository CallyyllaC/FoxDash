"""Search the recorded ECU responses for fuel-consumption parameters, and
check the CB+34 distance counter against the vehicle's odometer.

    python tools/ecu/fuel_and_distance.py CORPUS_DIR OUT.json [--odometer-km LO HI --odometer-date YYYY-MM-DD]

Read-only over a corpus built by build_corpus.py. Requires numpy.

Fuel search. FoxDash calculates fuel rate from injected mg/stroke x rpm. A
directly reported value would be one of three kinds, each tested on every
byte and big-endian 16-bit word of all five responses:

- an instantaneous rate (mg/s, L/h): should follow injFlow x rpm better than
  it follows injFlow or rpm alone;
- an economy value (L/100 km or km/L while moving): should follow
  rate / speed or its inverse;
- a cumulative fuel counter: should only ever count up within a journey, by
  amounts proportional to the fuel burnt in that journey.

Distance check. The counter's value in each capture is placed on the
capture's date and extrapolated to the owner's odometer reading date.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from analyse import COMMANDS, load, rnd, u16, u24  # noqa: E402

DENSITY = 0.835
LEN = {"21C98001": 44, "21CA8001": 44, "21CB8001": 37, "21CC8001": 29, "21CD8001": 15}


def corr(a: np.ndarray, b: np.ndarray, min_n: int = 100) -> float:
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < min_n or np.std(a[ok]) == 0 or np.std(b[ok]) == 0:
        return float("nan")
    return float(np.corrcoef(a[ok], b[ok])[0, 1])


def capture_date(name: str) -> dt.datetime:
    m = re.search(r"(\d{8})_(\d{6})", name)
    return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--odometer-km", nargs=2, type=float, default=(169_000.0, 172_200.0))
    ap.add_argument("--odometer-date", default="2026-11-26")
    args = ap.parse_args()

    captures, cap, J = load(args.corpus)
    t = J["21CB8001"][0]
    c9, cb, cc = J["21C98001"][1], J["21CB8001"][1], J["21CC8001"][1]
    rpm = u16(cc, 0).astype(float)
    kmh = cc[:, 2].astype(float)
    inj = u16(c9, 14) * 0.1
    rate_lph = inj * 1e-3 * rpm / 2 / 60 * 4 * 3600 / (DENSITY * 1000)
    run = rpm > 600
    moving = run & (kmh >= 20) & (inj > 0.5)
    l100 = np.where(moving, rate_lph / np.maximum(kmh, 1) * 100, np.nan)
    kml = np.where(moving, 100 / l100, np.nan)
    same = np.r_[False, cap[1:] == cap[:-1]]
    dts = np.r_[0.0, np.diff(t)]
    step = same & (dts > 0) & (dts <= 3)

    # Per-capture fuel burnt and distance, integrated as FoxDash does.
    fuel_l = np.where(step, rate_lph * dts / 3600, 0.0)
    dist_km = np.where(step, kmh * dts / 3600, 0.0)
    caps = sorted(set(cap.tolist()))
    cap_fuel = np.array([fuel_l[cap == c].sum() for c in caps])
    cap_km = np.array([dist_km[cap == c].sum() for c in caps])

    candidates = []
    for cmd in COMMANDS:
        body = J[cmd][1]
        for width in (1, 2):
            for off in range(0, LEN[cmd] - width + 1):
                if off < 3:
                    continue  # repeated RPM / speed header
                v = (body[:, off] if width == 1 else u16(body, off)).astype(float)
                if np.std(v[run]) == 0:
                    continue
                rr = run
                r_rate = corr(v[rr], rate_lph[rr])
                r_inj = corr(v[rr], inj[rr])
                r_rpm = corr(v[rr], rpm[rr])
                r_l100 = corr(v[moving], l100[moving])
                r_kml = corr(v[moving], kml[moving])
                # Counter behaviour: within-capture steps.
                d = np.diff(v)[step[1:]]
                nz = d[d != 0]
                up_share = float((nz > 0).mean()) if nz.size else float("nan")
                growth = np.array([v[cap == c][-1] - v[cap == c][0] if (cap == c).any() else 0 for c in caps])
                r_growth = corr(growth, cap_fuel, min_n=10) if np.count_nonzero(growth) >= 5 else float("nan")
                candidates.append({
                    "cmd": cmd, "off": off, "width": width,
                    "r_rate": rnd(r_rate), "r_inj": rnd(r_inj), "r_rpm": rnd(r_rpm),
                    "r_l100": rnd(r_l100), "r_kml": rnd(r_kml),
                    "up_share": rnd(up_share), "r_growth_vs_fuel": rnd(r_growth),
                    "rate_gain": rnd(abs(r_rate) - max(abs(r_inj), abs(r_rpm))) if np.isfinite(r_rate) else None,
                })

    def best(key, n=8, absval=True):
        rows = [c for c in candidates if c[key] is not None]
        return sorted(rows, key=lambda c: -(abs(c[key]) if absval else c[key]))[:n]

    # Monotonic within journeys (>= 98 % of changes upward), compared on the
    # amount each capture's value grew against fuel burnt and km driven.
    for c in candidates:
        body = J[c["cmd"]][1]
        v = (body[:, c["off"]] if c["width"] == 1 else u16(body, c["off"])).astype(float)
        growth = np.array([v[cap == k][-1] - v[cap == k][0] for k in caps])
        c["r_growth_vs_km"] = rnd(corr(growth, cap_km, min_n=10)) if np.count_nonzero(growth) >= 5 else None
    counters = [c for c in candidates if c["up_share"] is not None and c["up_share"] >= 0.98
                and c["r_growth_vs_fuel"] is not None]
    out = {
        "polls": int(len(t)),
        "captures": len(caps),
        "commands_recorded": list(COMMANDS),
        "fields_tested": len(candidates),
        "rate": {
            "top_by_r_rate": best("r_rate"),
            "top_by_gain_over_inputs": best("rate_gain", absval=False),
        },
        "economy": {"top_by_r_l100": best("r_l100"), "top_by_r_kml": best("r_kml")},
        "counters": sorted(counters, key=lambda c: -abs(c["r_growth_vs_fuel"]))[:10],
    }

    # ---------------------------------------------------------------- distance
    counter = u24(cb, 34).astype(float)
    per_cap = []
    for c in caps:
        sel = cap == c
        vals = counter[sel & (counter > 100_000)]
        if vals.size == 0:
            continue
        when = capture_date(captures[c])
        per_cap.append({
            "capture": captures[c], "date": when.isoformat(timespec="minutes"),
            "first_km": int(vals[0]), "last_km": int(vals[-1]),
            "integrated_km": rnd(dist_km[sel].sum(), 1),
        })
    per_cap.sort(key=lambda p: p["date"])
    life = u24(cb, 12).astype(float)
    okl = (counter > 100_000) & (life > 0) & (life < 1_000_000)
    life_plus = counter[okl] + life[okl]
    days = np.array([(dt.datetime.fromisoformat(p["date"]) - dt.datetime(2026, 1, 1)).total_seconds() / 86400 for p in per_cap])
    km = np.array([p["first_km"] for p in per_cap], dtype=float)
    slope, intercept = np.polyfit(days, km, 1)
    target = dt.datetime.fromisoformat(args.odometer_date)
    target_day = (target - dt.datetime(2026, 1, 1)).total_seconds() / 86400
    last = per_cap[-1]
    span_days = days[-1] - days[0]
    lo, hi = args.odometer_km
    gap_days = target_day - days[-1]
    out["distance"] = {
        "captures_with_counter": len(per_cap),
        "first": per_cap[0], "last": last,
        "span_days": rnd(span_days, 1),
        "counter_rise_km": int(km[-1] - km[0]),
        "integrated_speed_km": rnd(sum(p["integrated_km"] for p in per_cap), 1),
        "km_per_day_during_captures": rnd(slope, 1),
        "extrapolated_km_on_odometer_date": rnd(slope * target_day + intercept, 0),
        "odometer_reading_km": [lo, hi],
        "odometer_date": args.odometer_date,
        "days_since_last_capture": rnd(gap_days, 1),
        "km_per_day_needed_since_last_capture": [rnd((lo - last["last_km"]) / gap_days, 1), rnd((hi - last["last_km"]) / gap_days, 1)],
        "miles_reading_if_counter_were_miles": [int(last["last_km"]), "far above the 105,000-107,000 mi odometer"],
        "dpf_life_plus_counter_km": {"min": int(life_plus.min()), "median": int(np.median(life_plus)), "max": int(life_plus.max())},
        "per_capture": per_cap,
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    SEP = chr(10) + "  "

    def brief(rows, keys):
        return [" ".join([f"{r['cmd'][2:4]}+{r['off']}/{r['width']}"] + [f"{k}={r[k]}" for k in keys]) for r in rows]
    print("fields tested", out["fields_tested"])
    print("rate:", *brief(out["rate"]["top_by_r_rate"][:6], ("r_rate", "r_inj", "r_rpm")), sep=SEP)
    print("gain:", *brief(out["rate"]["top_by_gain_over_inputs"][:6], ("r_rate", "r_inj", "r_rpm", "rate_gain")), sep=SEP)
    print("l100:", *brief(out["economy"]["top_by_r_l100"][:6], ("r_l100", "r_inj")), sep=SEP)
    print("kml:", *brief(out["economy"]["top_by_r_kml"][:6], ("r_kml", "r_inj")), sep=SEP)
    print("counters:", *brief(out["counters"], ("up_share", "r_growth_vs_fuel", "r_growth_vs_km")), sep=SEP)
    print(json.dumps({k: v for k, v in out["distance"].items() if k != "per_capture"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
