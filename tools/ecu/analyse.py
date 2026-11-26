"""Reproduce the WP2 ECU evidence from a corpus built by build_corpus.py.

    python tools/ecu/analyse.py CORPUS_DIR OUT.json

Every number quoted in docs/review/wp2-ecu-findings.md and the ECU report is
computed here from the recorded responses (read-only). Offsets are 0-based
into the response body after the 61 FF header; multi-byte values are
big-endian. Requires numpy.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

COMMANDS = ("21C98001", "21CA8001", "21CB8001", "21CC8001", "21CD8001")


def u16(b, o):
    return b[:, o] * 256 + b[:, o + 1]


def u24(b, o):
    return b[:, o] * 65536 + b[:, o + 1] * 256 + b[:, o + 2]


def load(corpus):
    captures = json.load(open(os.path.join(corpus, "corpus.json"), encoding="utf-8"))["captures"]
    raw = {}
    keys = None
    for cmd in COMMANDS:
        z = np.load(os.path.join(corpus, f"{cmd}.npz"))
        k = z["capture"].astype(np.int64) * 10_000_000 + z["sample"]
        raw[cmd] = (k, z["t"], z["body"].astype(np.int64))
        keys = set(k.tolist()) if keys is None else keys & set(k.tolist())
    keys = np.array(sorted(keys))
    joined = {}
    for cmd, (k, t, b) in raw.items():
        order = np.argsort(k, kind="stable")
        idx = order[np.searchsorted(k[order], keys)]
        joined[cmd] = (t[idx], b[idx])
    return captures, (keys // 10_000_000).astype(int), joined


def rnd(x, n=3):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def main() -> int:
    corpus, target = sys.argv[1], sys.argv[2]
    captures, cap, J = load(corpus)
    t = J["21CB8001"][0]
    c9, ca, cb, cc, cd = (J[c][1] for c in COMMANDS)
    rpm = u16(cc, 0).astype(float)
    spd = cc[:, 2].astype(float)
    run = rpm > 600
    same = np.r_[False, cap[1:] == cap[:-1]]
    out: dict = {"polls": int(len(t)), "captures": len(set(cap.tolist()))}

    # --- Header redundancy -------------------------------------------------
    out["header_agreement"] = {
        name: {"rpm_equal": rnd((u16(b, 0) == u16(cc, 0)).mean()), "speed_equal": rnd((b[:, 2] == cc[:, 2]).mean())}
        for name, b in (("21C98001", c9), ("21CA8001", ca), ("21CB8001", cb), ("21CD8001", cd))
    }

    # --- Distance: speed integral vs counter --------------------------------
    odo = u24(cb, 34)
    rows = []
    for c in np.unique(cap):
        m = cap == c
        if m.sum() < 500:
            continue
        tt, sp = t[m], spd[m]
        dt = np.diff(tt)
        ok = (dt > 0) & (dt < 3)
        integral = float(np.sum(((sp[1:] + sp[:-1]) / 2 * dt / 3600.0)[ok]))
        rows.append({"capture": captures[c][15:30], "integral_km": rnd(integral, 2), "counter_km": int(odo[m][-1] - odo[m][0])})
    out["distance"] = {
        "captures": rows,
        "total_integral_km": rnd(sum(r["integral_km"] for r in rows), 1),
        "total_counter_km": sum(r["counter_km"] for r in rows),
        "counter_step_km": int(np.gcd.reduce(np.unique(odo) - odo.min())) if len(np.unique(odo)) > 1 else None,
    }

    # --- Gear ratio histogram ------------------------------------------------
    gear = cc[:, 9]
    m = run & (spd > 10) & (cc[:, 25] < 5)
    ratio = spd[m] / rpm[m] * 1000
    hist, edges = np.histogram(ratio, bins=np.arange(4, 66, 0.5))
    out["gear_ratio"] = {
        "hist": hist.tolist(), "edges": [rnd(e, 1) for e in edges],
        "per_gear": {int(g): rnd(np.median(ratio[gear[m] == g]), 2) for g in range(1, 7) if (gear[m] == g).sum() > 100},
        "per_gear_n": {int(g): int((gear[m] == g).sum()) for g in range(0, 10) if (gear[m] == g).sum()},
    }

    # --- Lambda vs air/fuel ------------------------------------------------
    air = u16(ca, 39).astype(float)
    air_t = u16(ca, 37).astype(float)
    fuel = u16(c9, 14) * 0.1
    lam = u16(cb, 4) * 0.001
    m = run & (fuel > 2) & (lam < 7.9) & (air > 50)
    calc = air[m] / (fuel[m] * 14.5)
    bins = np.arange(1.0, 6.01, 0.25)
    med, q1, q3, ns = [], [], [], []
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = (calc >= lo) & (calc < hi)
        ns.append(int(sel.sum()))
        if sel.sum() >= 50:
            med.append(rnd(np.median(lam[m][sel]))); q1.append(rnd(np.percentile(lam[m][sel], 25))); q3.append(rnd(np.percentile(lam[m][sel], 75)))
        else:
            med.append(None); q1.append(None); q3.append(None)
    cut = run & (fuel <= 0.05)
    out["lambda"] = {
        "n": int(m.sum()), "median_ratio": rnd(np.median(lam[m] / calc)), "iqr_ratio": [rnd(x) for x in np.percentile(lam[m] / calc, [25, 75])],
        "pearson": rnd(np.corrcoef(lam[m], calc)[0, 1]), "bin_centres": [rnd(x, 3) for x in (bins[:-1] + 0.125)],
        "bin_median": med, "bin_q1": q1, "bin_q3": q3, "bin_n": ns,
        "saturated_when_fuel_zero": rnd((lam[cut] >= 8).mean()), "fuel_zero_when_saturated": rnd((fuel[run & (lam >= 8)] <= 0.05).mean()),
    }

    # --- Regeneration events -------------------------------------------------
    status = cb[:, 27]
    last = u16(cb, 28)
    soot = u16(cb, 9)
    temp = u16(cb, 25)
    temp_alt = u16(cb, 23)
    events = []
    for c in np.unique(cap):
        mm = np.where(cap == c)[0]
        reg = mm[status[mm] == 0x1C]
        if len(reg) < 20:
            continue
        a, z = reg[0], reg[-1]
        lo, hi = max(mm[0], a - 400), min(mm[-1], z + 400)
        idx = np.arange(lo, hi + 1)
        idx = idx[cap[idx] == c][::2]
        resets = mm[np.where(np.diff(last[mm]) < -100)[0] + 1]
        events.append({
            "capture": captures[c][15:30], "start_s": 0.0,
            "t": [rnd(x - t[a], 1) for x in t[idx]], "soot": soot[idx].tolist(), "temp": temp[idx].tolist(),
            "last_km": last[idx].tolist(), "status": status[idx].tolist(), "speed": spd[idx].astype(int).tolist(),
            "duration_min": rnd((t[z] - t[a]) / 60, 1), "last_km_at_start": int(last[a]),
            "reset_offset_s": rnd(t[resets[0]] - t[a], 1) if len(resets) else None,
            "soot_at_start": int(soot[a]), "temp_median_regen": rnd(np.median(temp[reg]), 0),
        })
    out["regen"] = {
        "status_counts": {f"0x{int(v):02X}": int(n) for v, n in zip(*np.unique(status, return_counts=True))},
        "events": events,
        "temp_alt_abs_diff_p99": rnd(np.percentile(np.abs(temp - temp_alt), 99), 1),
        "temp_outside_regen_median": rnd(np.median(temp[status == 0x10]), 0),
    }

    # --- Slow DPF / additive fields by capture --------------------------------
    life = u24(cb, 12)
    remain = u16(cb, 19)
    dosed = u16(cb, 21)
    vol = u16(cb, 17)
    # The Pi clock is restored to an old time at each boot, so timestamps are
    # only valid within one capture: order across captures by odometer.
    order = np.argsort(odo, kind="stable")
    slow = []
    for c in sorted(np.unique(cap), key=lambda c: odo[cap == c][0]):
        mm = cap == c
        if mm.sum() < 200 or "mapped_engine" in captures[c]:
            continue
        i0, i1 = np.where(mm)[0][[0, -1]]
        slow.append({"capture": captures[c][15:30], "odo": [int(odo[i0]), int(odo[i1])], "life": [int(life[i0]), int(life[i1])],
                     "soot": [int(soot[i0]), int(soot[i1])], "last": [int(last[i0]), int(last[i1])],
                     "remain": [int(remain[i0]), int(remain[i1])], "dosed": [int(dosed[i0]), int(dosed[i1])],
                     "ash": [int(cb[i0, 11]), int(cb[i1, 11])]})
    out["slow"] = slow
    out["additive_identity_all_polls"] = bool(np.all(remain + dosed == vol))
    out["life_vs_distance"] = {"life_drop": int(life[order][0] - life[order][-1]), "distance": int(odo[order][-1] - odo[order][0]),
                               "steps": {int(k): int(v) for k, v in zip(*np.unique(np.diff(life[order])[np.diff(life[order]) != 0], return_counts=True))}}
    # Regeneration history implied by odometer - km since last regen.
    implied = np.unique(odo - last)
    clusters = []
    for v in implied:
        if not clusters or v - clusters[-1][-1] > 50:
            clusters.append([v])
        else:
            clusters[-1].append(v)
    out["implied_regen_odometer"] = [int(np.median(c)) for c in clusters]

    # --- Constants -------------------------------------------------------------
    consts = {}
    for name, value in (("21CC8001 16-17", u16(cc, 16)), ("21CC8001 18-19", u16(cc, 18)), ("21CC8001 20-21", u16(cc, 20)),
                        ("21CC8001 13", cc[:, 13]), ("21CB8001 17-18", vol), ("21CB8001 30-31", u16(cb, 30)),
                        ("21CD8001 12", cd[:, 12]), ("21CD8001 13-14", u16(cd, 13)), ("21C98001 31", c9[:, 31])):
        u = np.unique(value)
        consts[name] = {"distinct": int(len(u)), "value": int(u[0])}
    out["constants"] = consts

    # --- Status bits -------------------------------------------------------------
    st = cc[:, 3]
    clutch = cc[:, 25]
    dv = np.r_[0, np.diff(spd)] / np.maximum(0.2, np.r_[1, np.diff(t)])
    dv[~same] = 0
    bits = {}
    for bit in (0, 1, 2, 4):
        v = (st >> bit) & 1
        bits[f"bit{bit}"] = {
            "clutch_pressed": rnd(v[clutch > 50].mean()), "clutch_released": rnd(v[clutch == 0].mean()),
            "hard_decel": rnd(v[dv < -1.5].mean()), "throttle_open": rnd(v[cc[:, 8] > 0].mean()),
            "gear_1_3": rnd(v[run & (gear >= 1) & (gear <= 3)].mean()), "gear_4_6": rnd(v[run & (gear >= 4) & (gear <= 6)].mean()),
        }
    out["status_bits"] = bits
    oil = (cc[:, 23] >> 1) & 1
    out["oil_bits"] = {"cc23_bit1_engine_off": rnd(oil[rpm == 0].mean()), "cc23_bit1_running": rnd(oil[run].mean()),
                       "cd11_engine_off": rnd(cd[rpm == 0, 11].mean()), "cd11_running": rnd(cd[run, 11].mean())}

    # --- Air-mass tracking and the flow alert --------------------------------
    drive = run & (spd > 5)
    err = air - air_t
    hist, edges = np.histogram(np.clip(np.abs(err[drive]), 0, 300), bins=np.arange(0, 305, 5))
    out["air_tracking"] = {
        "abs_err_p50": rnd(np.median(np.abs(err[drive])), 1), "abs_err_p90": rnd(np.percentile(np.abs(err[drive]), 90), 1),
        "hist": hist.tolist(), "edges": edges.tolist(),
        "alert_share_20mg": rnd((np.abs(err[drive]) > 20).mean()),
        "alert_share_tolerance": rnd((np.abs(err[drive]) > np.maximum(55.0, 0.11 * np.abs(air_t[drive]))).mean()),
    }
    tol = np.abs(err) > np.maximum(55.0, 0.11 * np.abs(air_t))
    fuelled = fuel > 0.05
    out["air_tracking"].update({
        "tolerance_share_in_fuel_cut": rnd(tol[drive & ~fuelled].mean()),
        "tolerance_share_fuelled": rnd(tol[drive & fuelled].mean()),
        "alert_share_tolerance_fuel_gated": rnd((tol & fuelled)[drive].mean()),
    })
    mix = u16(ca, 33).astype(float)
    cmd = ca[:, 16]
    out["air_mixer_word"] = {
        "r_target": rnd(np.corrcoef(mix, cmd)[0, 1]), "rest_median": rnd(np.median(mix[cmd == 0]), 0),
        "by_command": {f"{lo}-{hi - 1}": rnd(np.median(mix[(cmd >= lo) & (cmd < hi)]), 0) for lo, hi in ((1, 30), (30, 70), (70, 101))},
    }

    # --- Temperatures at session start ----------------------------------------
    starts = []
    for c in np.unique(cap):
        idx = np.where((cap == c) & run)[0]
        if len(idx) < 50:
            continue
        i = idx[0]
        if cd[i, 3] - 50 < 45:
            starts.append({"coolant": int(cd[i, 3] - 50), "fuel": int(c9[i, 28] - 50), "intake": int(ca[i, 5] - 50),
                           "airflow": int(ca[i, 4] - 50), "external": int(ca[i, 32] - 50), "filtered_amb": rnd(cc[i, 22] * 0.25, 1)})
    out["cold_starts"] = starts

    # --- Byte map: classification of every body byte ---------------------------
    bytemap = {}
    for cmd, b in zip(COMMANDS, (c9, ca, cb, cc, cd)):
        cls = []
        for off in range(b.shape[1]):
            col = b[:, off]
            distinct = len(np.unique(col))
            change = float((np.diff(col) != 0)[same[1:]].mean())
            cls.append("constant" if distinct == 1 else "slow" if change < 0.01 else "moving")
        bytemap[cmd] = cls
    out["bytemap"] = bytemap

    # Soot accumulation per km on journeys without a regeneration (O-1 unit check).
    rates = []
    for c in np.unique(cap):
        mm = np.where(cap == c)[0]
        if len(mm) < 300 or (status[mm] == 0x1C).any():
            continue
        dt = np.diff(t[mm])
        ok = (dt > 0) & (dt < 3)
        km = float(np.sum(((spd[mm][1:] + spd[mm][:-1]) / 2 * dt / 3600)[ok]))
        if km < 5:
            continue
        rates.append({"capture": captures[c][15:30], "km": rnd(km, 1), "mean_kmh": rnd(np.mean(spd[mm]), 0),
                      "soot_counts_per_km": rnd((soot[mm][-1] - soot[mm][0]) / km, 1)})
    out["soot_rates"] = sorted(rates, key=lambda r: r["mean_kmh"])

    with open(target, "w", encoding="utf-8") as handle:
        json.dump(out, handle, separators=(",", ":"))
    print(json.dumps({k: v for k, v in out.items() if k in ("polls", "captures", "header_agreement", "lambda", "life_vs_distance", "additive_identity_all_polls", "air_tracking")}, default=str)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
