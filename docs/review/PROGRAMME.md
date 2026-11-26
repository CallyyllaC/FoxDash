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
| 2.2 Independent discovery | Validated | `tools/ecu/build_corpus.py`, `byte_survey.py`; corpus of 127,599 polls |
| 2.3 Protocol / decoding review | Validated | No offset/width/scale errors in 92 fields; lambda identified; see `wp2-ecu-findings.md` |
| 2.4 Automotive telemetry | Validated | Distance, gear, lambda, regen, additive, DPF, temperatures, status bits |
| 2.5 External research | Validated | Forum sources on additive estimation (see findings §4) |
| 2.6 Parameter catalogue | Validated | `ecu-parameter-catalogue.md` |
| 2.7 Automotive logic review | Validated | Flow alert corrected; others justified; D4/O-1 owner decisions |
| 2.8 Decoding corrections + tests | Validated | `d8936a9`, `959ba4a`; `tests/test_ecu_wp2.py` (real responses) |
| 2.9 HTML ECU report | Validated | `wp2-ecu-report.html` (published privately: https://claude.ai/artifact/7s7aJxA8CVuPcRRAm1hkVe) |
| Independent review of interpretations | Validated | 2 refuted, 3 weakened, all corrected (`959ba4a`); findings §8 |
| Final code review of the change set | Validated | No high-severity findings; 3 low-severity unknown-log issues fixed in `2cd88da` |
| Hardware / external validation | Blocked (hardware) | Catalogue V1–V6, `deployment-plan.md` |

## Owner decisions (recorded 2026-11-25)

| ID | Decision | Owner ruling | Status |
|---|---|---|---|
| D1 | Log fsync cadence | **Approved:** time-based 5 s fsync, forced sync at finalisation and shutdown, logging failures stay isolated | Validated (`ad86bfd`): reader logging −54 %, 0 fsync on reader |
| D2 | Dashboard colour pulses | **Retain** existing pulses, frequencies and heartbeat; only output-identical optimisations | Closed (no change) |
| D3 | Bar easing snap within one sub-cell | **Conditional:** only with a measured net gain and indistinguishable visuals | Validated (`cd62722`): refresh −36 %; ≤1 cell on ≤3 bars for ≤0.3 s |
| D4 | Alert persistence | **Rejected:** no persistence, smoothing or hysteresis; immediate deviation feedback is intended. Flow threshold correction accepted, to be documented. | Closed: documented (wp2-ecu-findings §5a); immediacy tested (`4424d44`) |
| O-1 | Inferred units (soot g) | **Retain** physically plausible inferred units; classify confirmed / inferred / unknown; investigate competing interpretations | Closed: unit classes in catalogue; soot g×0.001 supported (13–65 mg/km) |

| — | Dashboard (WP2 discoveries) | Lambda + warm-up, "~" estimates, fuel-cut cue | Validated (`4166b0f`, `2a5bfff`, `4ad44eb`); screenshots in `screens/` |
| — | Fuel use revision (owner, 2026-11-26) | Restore the Driver acceleration range; fuel in L/h only (instant, journey average, journey litres) in debug and logs; keep data for later mpg / L/100 km; look for ECU fuel parameters; check the distance counter against the odometer (169,000–172,200 km) | Done (`d2f6371`): no ECU fuel parameter exists; counter consistent with the odometer; DPF life end-point ~175,900 km (wp2-ecu-findings §5d–e) |
| — | Scores review | Every score re-scored on all polls; one cue fixed; scores otherwise identical | Validated (`wp2-score-review.md`) |
| — | Regime-training smoke | Passes with declared deps (pandas 3.1.1, scikit-learn 1.9.1); now skips clearly without | Validated (`d2b00b6`) |
| — | Independent final review | No high/medium findings; 3 low fixed | Validated (`4ad44eb`) |

Additional owner requests (same date):

- **Dashboard:** expose WP2 discoveries in the dashboard (lambda; regen countdown wording; additive dosing; DPF life precision; misleading labels) without clutter.
- **Scores:** review every score, derived metric, classification and feedback mechanism against the WP2 catalogue.
- **Validation:** regime-training smoke dependency check, screenshots, benchmarks, replays and an independent final review.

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
| `9f54d61`, `6fef0c9` | 1 | tools: bench LED cache; docs: WP1 findings, ledger, hardware plan |
| `e550b21` | 1 | docs: WP1 HTML report |
| `d8936a9` | 2 | feat(ecu): evidence-backed decoding corrections |
| `359b04a` | 2 | tools(ecu): corpus, survey and evidence analysis |
| `959ba4a` | 2 | fix(ecu): apply the independent review of the interpretations |
| `adf2506` | 2 | docs(ecu): findings, catalogue, report, deployment plan |
| `8e1b6be` | — | docs: consolidated summary and ledger |
| `2cd88da` | 1 | fix: unknown-byte log robustness (final code review) |
| `78ef92b` | — | docs: owner decisions recorded |
| `ad86bfd` | D1 | perf: 5 s background fsync |
| `cd62722` | D3 | perf: bar cell snap + settled-card skip |
| `2a5bfff` | 2 | fix(scores): no "shift up" cue during fuel cut |
| `4166b0f` | 2 | feat(dashboard): lambda and economy rows; "~" estimates |
| `f9d807b` | — | docs: before/after screenshots |
| `4424d44` | D4 | test: immediate deviation feedback |
| `d2b00b6` | — | tools(smoke): regime trainer skip message |
| `2f7bb34` | — | docs: score review, unit classes, D1–D4 outcomes |
| `4ad44eb` | — | fix: final-review follow-ups |
| `02c8afc` | — | docs: hardware checks H9–H14 |
| `7ee52a1` | — | docs: owner-decision ledger; soot-rate evidence |
| `360cb6b` | — | docs: final reports, screenshots, evidence, summary |
| `4947a17` | — | docs: close the programme ledger |
| `d2f6371` | rev | feat(fuel): Driver acceleration row restored; fuel use in L/h only |

## Reproducing the WP1 evidence

```
python -m unittest discover -s tests
python tools/bench/bench_pipeline.py <psa_raw_blocks_*.csv> --polls 1500 --repeat 3
python tools/bench/bench_ui.py <psa_raw_blocks_*.csv> --polls 300 [--mode hash --out frames.json]
```

Baseline comparisons run the same bench scripts against `git archive bdae72c`.

## Reproducing the WP2 evidence

```
python tools/ecu/build_corpus.py CORPUS_DIR backup/FoxDash_Runtime_Refactor/CarOBD/logs backup/CarOBD/logs
python tools/ecu/byte_survey.py CORPUS_DIR survey.json
python tools/ecu/analyse.py CORPUS_DIR docs/review/data/ecu_evidence.json
```

(needs numpy; `build_corpus.py` reads the captures read-only.)

## Next action

Programme complete locally (2026-11-26), including the owner's fuel-use
revision. Final validation on the committed tree: 180 tests pass, all smoke tests pass (regime training with its
declared dependencies), and three recorded journeys replay cleanly. Both
HTML reports carry the final benchmarks and screenshots. Next is the
separate deployment and hardware-validation phase (`deployment-plan.md`,
checks H1–H14). Nothing has been deployed or pushed.
