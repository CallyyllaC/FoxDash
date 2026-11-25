"""Evidence for the score review from two score_replay.py outputs.

    python tools/ecu/score_review.py BASE.npz NEW.npz OUT.json

BASE is the corpus scored by the original build (bdae72c), NEW by the
current build. Produces the correlation, scenario, DPF-restriction, lambda
and engine-braking evidence used in docs/review/wp2-score-review.md and the
ECU report.
"""
from __future__ import annotations

import json
import sys

import numpy as np


def corr(a, b, m):
    m = m & np.isfinite(a) & np.isfinite(b)
    return round(float(np.corrcoef(a[m], b[m])[0, 1]), 3)


def main() -> int:
    base = {k: v for k, v in np.load(sys.argv[1]).items()}
    new = {k: v for k, v in np.load(sys.argv[2]).items()}
    assert np.array_equal(base["t"], new["t"]), "different poll order"
    g = new
    rpm = g["rpm"]
    run = rpm > 600
    kmh = g["speed_mph"] / 0.621371
    moving = run & (kmh > 5)
    fc = g["fuel_cut"]
    out: dict = {"polls": int(len(rpm))}

    names = ["injFlow", "boostTargetProxy", "railTargetProxy", "fuelFlowReg", "absLoadProxy", "pedalProxy"]
    out["demand_inputs"] = {"names": names, "matrix": [[corr(g[a], g[b], run) for b in names] for a in names],
                            "demand_vs_injflow": corr(g["engineDemandProxy"], g["injFlow"], run)}
    out["flow_vs_delivery"] = corr(g["effFlow"], g["moodDelivery"], run)

    flow = g["airFlowMeasured"] * rpm / 2 * 4 / 1e6 * (g["fapTemp"] + 273.0) / 293.0
    dp = g["dpfDiffProxy"]
    ok = run & (flow > 0.5) & np.isfinite(dp)
    restr = np.where(ok, dp / np.maximum(flow, 1e-6), np.nan)
    hi = ok & (dp > 150)
    out["dpf_strain"] = {"dp_over_150_share": round(float(hi[run].mean()), 4),
                         "flow_ratio": round(float(np.median(flow[hi]) / np.median(flow[ok])), 2),
                         "restriction_ratio": round(float(np.nanmedian(restr[hi]) / np.nanmedian(restr[ok])), 2),
                         "dp_vs_flow": corr(dp, flow, ok)}

    lam = g["lambda"]
    lm = run & ~fc & (lam < 7.9) & np.isfinite(lam)
    out["lambda_vs_scores"] = {"demand": corr(lam, g["engineDemandProxy"], lm), "efficiency": corr(lam, g["efficiencyScore"], lm),
                               "strain": corr(lam, g["moodStrain"], lm), "injflow": corr(lam, g["injFlow"], lm)}

    st = g["drivingState"]
    out["fuel_cut_by_state"] = {s: round(float(fc[run & (st == s)].mean()), 3) for s in ("coasting", "engine-braking", "cruise", "braking")}

    def scenario(m):
        return {"n": int(m.sum()),
                "eff_base": round(float(np.nanmedian(base["efficiencyScore"][m])), 1), "eff_new": round(float(np.nanmedian(g["efficiencyScore"][m])), 1),
                "mood_base": round(float(np.nanmedian(base["moodScore"][m])), 1), "mood_new": round(float(np.nanmedian(g["moodScore"][m])), 1),
                "cue_changed": round(float((base["guidanceReason"][m] != g["guidanceReason"][m]).mean()), 4),
                "guidance_changed": round(float((np.abs(np.nan_to_num(base["guidanceCorrection"][m]) - np.nan_to_num(g["guidanceCorrection"][m])) > 1e-9).mean()), 4)}

    valid = np.array([v == v for v in g["efficiencyScore"]])
    out["scenarios"] = {
        "Economical cruising": scenario(moving & (kmh > 90) & (g["pedalProxy"] >= 15) & (g["pedalProxy"] <= 45)),
        "Aggressive acceleration": scenario(moving & (g["pedalProxy"] >= 70)),
        "Idle": scenario(run & (kmh < 1)),
        "Cold start idle": scenario(run & (kmh < 1) & (g["coolant"] < 40)),
        "Engine braking / fuel cut": scenario(moving & fc),
        "Sustained high load": scenario(moving & (g["engineDemandProxy"] > 60)),
        "DPF regeneration": scenario(run & (g["dpfStatus"] == "REGEN")),
    }
    # Every recorded poll carried valid core telemetry, so the missing-data
    # case is covered by synthetic tests and the "21CC8001 missing" scene.
    out["invalid_telemetry_polls"] = int((~valid).sum())
    out["changes_vs_base"] = {
        k: round(float(np.mean(np.abs(np.nan_to_num(base[k]) - np.nan_to_num(g[k])) > 1e-9)), 4)
        for k in ("efficiencyScore", "moodScore", "engineDemandProxy", "guidanceCorrection")
    }
    out["changes_vs_base"].update({k: round(float(np.mean(base[k] != g[k])), 4) for k in ("drivingState", "guidanceReason", "moodState")})

    # A representative engine-braking event: longest fuel-cut run in gear above 2,200 rpm.
    m = moving & fc & (st == "engine-braking") & (rpm > 2200)
    best, cur, start = (0, 0), 0, 0
    for i, v in enumerate(m):
        if v:
            if cur == 0:
                start = i
            cur += 1
            if cur > best[1]:
                best = (start, cur)
        else:
            cur = 0
    a, n = best
    lo, hi_ = max(0, a - 25), a + n + 25
    sl = slice(lo, hi_)
    t0 = g["t"][a]
    out["engine_braking_event"] = {
        "t": [round(float(x - t0), 2) for x in g["t"][sl]], "rpm": g["rpm"][sl].round(0).tolist(),
        "kmh": kmh[sl].round(1).tolist(), "fuel": np.nan_to_num(g["injFlow"][sl]).round(1).tolist(),
        "guidance_base": np.nan_to_num(base["guidanceCorrection"][sl]).round(3).tolist(),
        "guidance_new": np.nan_to_num(g["guidanceCorrection"][sl]).round(3).tolist(),
        "reason_base": base["guidanceReason"][sl].tolist(), "reason_new": g["guidanceReason"][sl].tolist(),
        "state": st[sl].tolist(),
    }
    with open(sys.argv[3], "w", encoding="utf-8") as handle:
        json.dump(out, handle, separators=(",", ":"))
    print(json.dumps({k: v for k, v in out.items() if k != "engine_braking_event"}, indent=1)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
