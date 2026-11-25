"""Build a byte-level corpus from recorded psa_raw_blocks captures (read-only).

Output: one .npz per command with, for every successfully reassembled
response, the capture index, poll sample, timestamp (epoch s) and body bytes.
Body lengths are checked; a response whose length differs from the command's
modal length is counted and excluded rather than padded.

    python tools/ecu/build_corpus.py OUT_DIR CAPTURE_DIR [CAPTURE_DIR ...]
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import glob
import json
import os
import sys

import numpy as np

csv.field_size_limit(1 << 24)


def main() -> int:
    out, dirs = sys.argv[1], sys.argv[2:]
    os.makedirs(out, exist_ok=True)
    # The same early capture can exist in more than one backup folder: keep
    # one copy per file name.
    by_name: dict[str, str] = {}
    for d in dirs:
        for f in sorted(glob.glob(os.path.join(d, "psa_raw_blocks_*.csv"))):
            by_name.setdefault(os.path.basename(f), f)
    files = [by_name[name] for name in sorted(by_name)]
    rows: dict[str, list] = collections.defaultdict(list)
    lengths: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    captures = []
    for ci, path in enumerate(files):
        captures.append(os.path.basename(path))
        try:
            with open(path, encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    if row.get("phase") != "poll" or row.get("parse_status") != "ok":
                        continue
                    body = row.get("body_hex") or ""
                    if not body:
                        continue
                    try:
                        t = dt.datetime.fromisoformat(row["timestamp"]).timestamp()
                        sample = int(row.get("sample") or 0)
                    except (ValueError, KeyError):
                        continue
                    data = bytes.fromhex(body)
                    command = row["command"]
                    lengths[command][len(data)] += 1
                    rows[command].append((ci, sample, t, data))
        except (OSError, UnicodeError, csv.Error) as exc:
            print("skip", path, exc)
    summary = {"captures": captures, "commands": {}}
    for command, items in rows.items():
        modal = lengths[command].most_common(1)[0][0]
        keep = [item for item in items if len(item[3]) == modal]
        body = np.frombuffer(b"".join(item[3] for item in keep), dtype=np.uint8).reshape(len(keep), modal)
        np.savez_compressed(
            os.path.join(out, f"{command}.npz"),
            capture=np.array([i[0] for i in keep], dtype=np.int16),
            sample=np.array([i[1] for i in keep], dtype=np.int32),
            t=np.array([i[2] for i in keep], dtype=np.float64),
            body=body,
        )
        summary["commands"][command] = {"responses": len(items), "kept": len(keep), "body_len": modal,
                                        "length_histogram": dict(lengths[command])}
    with open(os.path.join(out, "corpus.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=1)
    print(json.dumps(summary["commands"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
