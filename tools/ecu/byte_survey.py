"""Independent per-byte survey of the corpus (no field-map knowledge used).

For every command/offset: distinct values, change rate between consecutive
polls of the same capture, range, and per-bit toggle rates. For each adjacent
pair (i, i+1) it tests the big-endian 16-bit hypothesis: when byte i+1 wraps
(|delta| > 128) does byte i step by ±1 in the same poll? A high carry ratio
means i is the high byte of a 16-bit counter-like value.

    python tools/ecu/byte_survey.py CORPUS_DIR OUT.json
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np


def survey(path: str) -> dict:
    data = np.load(path)
    body = data["body"].astype(np.int32)
    capture = data["capture"]
    same = capture[1:] == capture[:-1]  # consecutive polls within one capture
    out = {"n": int(body.shape[0]), "bytes": [], "pairs": []}
    for off in range(body.shape[1]):
        col = body[:, off]
        d = np.diff(col)[same]
        bits = ((col[:, None] >> np.arange(8)) & 1)
        toggles = (np.abs(np.diff(bits, axis=0))[same]).mean(axis=0)
        values, counts = np.unique(col, return_counts=True)
        p = counts / counts.sum()
        out["bytes"].append({
            "offset": off, "distinct": int(values.size), "min": int(col.min()), "max": int(col.max()),
            "median": float(np.median(col)), "change_rate": float((d != 0).mean()),
            "mean_abs_step": float(np.abs(d).mean()), "entropy_bits": float(-(p * np.log2(p)).sum()),
            "bit_toggle": [round(float(x), 4) for x in toggles],
            "bit_one_share": [round(float(x), 4) for x in bits.mean(axis=0)],
            "top_values": [[int(v), int(c)] for v, c in sorted(zip(values, counts), key=lambda vc: -vc[1])[:8]],
        })
    for off in range(body.shape[1] - 1):
        hi, lo = body[:, off], body[:, off + 1]
        dlo, dhi = np.diff(lo)[same], np.diff(hi)[same]
        wraps = np.abs(dlo) > 128
        carry = float((np.sign(dhi[wraps]) == -np.sign(dlo[wraps])).mean()) if wraps.any() else None
        word = hi * 256 + lo
        dw = np.abs(np.diff(word))[same]
        out["pairs"].append({"offset": off, "lo_wraps": int(wraps.sum()), "carry_ratio": carry,
                             "word_step_med": float(np.median(dw)), "word_step_p99": float(np.percentile(dw, 99))})
    return out


def main() -> int:
    corpus, target = sys.argv[1], sys.argv[2]
    result = {}
    for name in sorted(os.listdir(corpus)):
        if name.endswith(".npz"):
            result[name[:-4]] = survey(os.path.join(corpus, name))
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
