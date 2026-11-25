"""Replay every recorded poll through the scoring engine (score review).

    python tools/ecu/score_replay.py CORPUS_DIR OUT.npz [--root PACKAGE_ROOT]

Rebuilds each poll's decoded canonical row from the corpus bodies with the
package's own decoder, runs a fresh CalibratedTelemetryEngine per capture on
the capture's own clock, and stores the scores, states, guidance and the raw
inputs used by docs/review/wp2-score-review.md. ``--root`` lets an older
build (for example ``git archive bdae72c``) score the same polls.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

COMMANDS = ("21C98001", "21CA8001", "21CB8001", "21CC8001", "21CD8001")
FLOATS = ("rpm", "speed_mph", "pedalProxy", "loadProxy", "absLoadProxy", "engineDemandProxy", "injFlow",
          "boostTargetProxy", "boostProxy", "boostErrorProxy", "railTargetProxy", "railProxy", "railErrorProxy",
          "airFlowSetting", "airFlowMeasured", "airFlowError", "fuelFlowReg", "efficiencyScore", "effOperatingZone",
          "effLoad", "effThermal", "effFlow", "moodScore", "moodThermalComfort", "moodStrain", "moodDelivery",
          "moodElectrical", "guidanceCorrection", "relativeAccel_mps2", "dpfDiffProxy", "fapTemp", "dpfSoot",
          "coolant", "batteryV", "egrError", "airMixerError")
STRINGS = ("drivingState", "guidanceReason", "moodState", "dpfStatus", "thermalState", "gear")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus")
    parser.add_argument("out")
    parser.add_argument("--root", default=None)
    args = parser.parse_args()
    if args.root:
        sys.path.insert(0, os.path.abspath(args.root))
    else:
        sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    from foxdash_lite.psa_protocol import build_canonical, decode_body
    from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine

    captures = json.load(open(os.path.join(args.corpus, "corpus.json"), encoding="utf-8"))["captures"]
    data = {}
    for cmd in COMMANDS:
        z = np.load(os.path.join(args.corpus, f"{cmd}.npz"))
        k = z["capture"].astype(np.int64) * 10_000_000 + z["sample"]
        data[cmd] = dict(zip(k.tolist(), zip(z["t"].tolist(), z["body"])))
    keys = sorted(set().union(*[set(v) for v in data.values()]))
    out = {name: [] for name in FLOATS + STRINGS + ("capture", "t", "lambda", "fuel_cut")}
    engine = None
    current = None
    for key in keys:
        capture = key // 10_000_000
        if capture != current:
            engine = CalibratedTelemetryEngine(session_id=str(capture))
            current = capture
        decoded = {}
        t = None
        for cmd in COMMANDS:
            item = data[cmd].get(key)
            if item is not None:
                t = item[0] if t is None else t
                decoded[cmd] = decode_body(cmd, bytes(item[1]))
        if not decoded:
            continue
        canonical = build_canonical(decoded)
        snapshot = engine.process(canonical, timestamp="", sample=int(key % 10_000_000), source_time_s=t)
        for name in FLOATS:
            value = getattr(snapshot, name, None)
            out[name].append(float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else np.nan)
        for name in STRINGS:
            out[name].append(str(getattr(snapshot, name, "")))
        lam = canonical.get("lambda", canonical.get("o2Mixture"))
        if lam is None and "21CB8001" in decoded:
            lam = decoded["21CB8001"]["O2mixture"]["value"]
        out["lambda"].append(float(lam) if isinstance(lam, (int, float)) else np.nan)
        fuel = canonical.get("injFlow")
        out["fuel_cut"].append(bool(isinstance(fuel, (int, float)) and fuel <= 0.05))
        out["capture"].append(capture)
        out["t"].append(t)
    np.savez_compressed(args.out, **{k: np.array(v) for k, v in out.items()})
    print("polls", len(out["t"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
