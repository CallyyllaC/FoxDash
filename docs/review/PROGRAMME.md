# FoxDash engineering and ECU review programme — plan and progress ledger

This file is the persistent plan and handover for the two-work-package review
started 2026-11-25. It is updated as work completes so the programme can be
resumed from the last recorded state without repeating finished work.

Status vocabulary: Pending · In progress · Implemented · Validated · Blocked ·
Deferred (with justification).

## Ground rules (from the programme brief)

- Local only. No SSH to the Pi, no deployment, no change to the live install,
  no live vehicle interrogation or experimental ECU commands.
- Validation uses recorded journeys, replay, mocks and simulated hardware.
- Preserve the ignition-shutdown, render-skip CPU fix, boot screen and
  hidden-cursor work (commits `f3e6419`, `d76565a`, `8619700`, `bdae72c`).
- WP1 must not change ECU field meanings, scaling or automotive
  interpretation; those belong to WP2.
- Separate, independently reviewable commits per validated change.

## Baseline (2026-11-25)

- Branch `main` at `bdae72c`, one commit ahead of `origin/main` (local only).
- Untracked `RELEASE.txt` (2026-09-08 release note) belongs to earlier work and
  is left untouched.
- One stale worktree directory `.claude/worktrees/lucid-mcnulty-256fbe` (not a
  registered git worktree; left untouched).
- Python 3.14.2 venv, Textual 8.2.8, Rich 15.0.0.
- Test suite: `python -m unittest discover -s tests` → **118 tests, all pass**.

## Data inventory (read-only; originals never modified)

| Location | Content | Notes |
|---|---|---|
| `backup/FoxDash_Runtime_Refactor/CarOBD/logs/` | 73 raw-block captures (`psa_raw_blocks_*`) + decoded/unknown/UI CSVs, 2026-06-17 … 2026-07-04, ~886 MB | Full ELM response text per poll; primary dataset for WP2 and replay |
| `backup/CarOBD/logs/` | 2026-06-17 early mapped-engine captures | Earliest captures |
| `~/CarOBD/logs/journey_*.zip` | 14 archived journeys 2026-06-19 … 2026-10-07 | Post-archive format, includes later sessions |
| `sample_data/replay_sample.csv` | Sanitised UI-display replay | Used by simulator / smoke tests |

## Work Package 1 — engineering review and optimisation

| Area | Status | Notes |
|---|---|---|
| 1.1 Baseline and inventory | Validated | See baseline above |
| 1.2 Code review (all modules) | Validated | Findings in `wp1-findings.md` (R1–R8, P1–P5, M1–M3, D1–D3) |
| 1.3 Preserve existing behaviour | Validated | Byte-identical logs (3,000 polls), bit-identical LED frames (22,200 ticks), SHA-identical UI frames (2,580 ticks) vs `bdae72c` |
| 1.4 Fixes + regression tests | Validated | R1–R8 fixed; 28 new tests (146 total) |
| 1.4 Performance baseline / after | Validated | `tools/bench/`; pipeline −43 % CPU, UI thread −10.5 % (desktop) |
| 1.4 Owner decisions | Blocked (owner) | D1 fsync cadence, D2 pulses, D3 easing |
| 1.5 HTML engineering report | Validated | `docs/review/wp1-engineering-report.html` (published privately: https://claude.ai/artifact/PUbv97RNw9hVHbxan4eee1) |
| Hardware validation | Blocked (hardware) | `hardware-validation.md` H1–H7 |

## Work Package 2 — ECU protocol and telemetry investigation

| Area | Status | Notes |
|---|---|---|
| 2.2 Independent discovery | Pending | |
| 2.3 Protocol / decoding review | Pending | |
| 2.4 Automotive telemetry | Pending | |
| 2.6 Parameter catalogue | Pending | |
| 2.7 Automotive logic review | Pending | |
| 2.8 Decoding corrections + tests | Pending | |
| 2.9 HTML ECU report | Pending | |

## Commits made by this programme

| Commit | WP | Summary |
|---|---|---|
| `795b274` | 1 | tools: replay recorded ELM captures through the real pipeline |
| `b9f7566` | 1 | fix R1/R3/R8: keep live telemetry running when session logging fails |
| `6becfd9` | 1 | fix R2: reject inconsistent ISO-TP responses |
| `9c711d2` | 1 | fix R4: re-initialise the adapter when the ECU stays silent |
| `c191174` | 1 | fix R5/R6/R7: replay and convert-log reproduce live calculations |
| `56fe3db` | 1 | perf P1: flush logs once per event |
| `3c12eff`, `021dbd1` | 1 | perf P2: LED target cache (+ test tolerance) |
| `16dc6c1` | 1 | tools: perf_counter timings in bench_ui |
| `8933bd0` | 1 | perf P3: alert-card restyling and texture strips |
| `eebd8f8` | 1 | perf P4: archiving CPU |
| (next) | 1 | tools: bench LED cache; docs: WP1 review |

## Reproducing the WP1 evidence

```
python -m unittest discover -s tests
python tools/bench/bench_pipeline.py <psa_raw_blocks_*.csv> --polls 1500 --repeat 3
python tools/bench/bench_ui.py <psa_raw_blocks_*.csv> --polls 300 [--mode hash --out frames.json]
```

Baseline comparisons run the same bench scripts against `git archive bdae72c`.

## Next action

WP1 complete. Start WP2 with the
independent raw-byte inventory (`tools/ecu/`).
