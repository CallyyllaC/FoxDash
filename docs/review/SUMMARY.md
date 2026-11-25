# FoxDash engineering and ECU review — consolidated summary

2026-11-25 · baseline `bdae72c` · all work local, nothing deployed.

| | Report | Detail |
|---|---|---|
| WP1 | [Engineering review](wp1-engineering-report.html) (published privately: https://claude.ai/artifact/PUbv97RNw9hVHbxan4eee1) | `wp1-findings.md` |
| WP2 | [ECU investigation](wp2-ecu-report.html) (published privately: https://claude.ai/artifact/7s7aJxA8CVuPcRRAm1hkVe) | `wp2-ecu-findings.md`, `ecu-parameter-catalogue.md` |
| Pi | [Deployment plan](deployment-plan.md) | `hardware-validation.md` |
| Ledger | [Programme ledger](PROGRAMME.md) | Commits, status, reproduction commands |

## Work package 1 — engineering review

- **8 defects fixed with regression tests.** The most serious: any logging
  failure (a full SD card, for example) was treated as an adapter fault, so
  the dashboard reconnected every poll and never showed data. Others: ISO-TP
  reassembly accepted lost or repeated CAN frames as valid shifted data; the
  unknown-byte log could drop a command for a whole journey; there was no
  recovery from a silent ECU; replay and `convert-log` did not reproduce
  live calculations.
- **Performance, desktop-measured, with output proven identical to
  `bdae72c`:** telemetry pipeline CPU −43 % (logging −34 %, write syscalls
  ~39 → ~5 per poll), LED worker −70 %, UI thread −10.5 % per tick, boot
  archiving −46 %.
- **Where the remaining CPU goes:** the dashboard UI is ~95 % of FoxDash's
  CPU. Its colour pulses (~35 %) and bar easing (~25 %) are design choices
  left for you (D2, D3), together with the log fsync cadence (D1).

## Work package 2 — ECU investigation

- **The earlier research holds up.** No wrong offset, width, endianness or
  physically checkable scaling among 92 field definitions.
- **New:** 21CB8001 +4 ("O2mixture") is exhaust lambda (median ratio 1.007
  to air/(fuel×14.5), 8.000 on fuel cut). It is now logged and shown in the
  debug card.
- **Corrected meaning:** regenerations are distance-scheduled every ~1000 km
  (two recorded, a third implied), so "Regen in" is a true countdown; the
  additive "deposits" field is the additive dosed (remaining + dosed = 940);
  DPF life left is a stepped estimate; the "filtered ambient" value is not
  ambient; four "measurements" are constants.
- **Feedback fix:** the flow-card alert was set at the median normal
  air-mass error and lit 43 % of driving. It now uses the engine's own
  tolerance while fuel is injected: 11.3 %.
- **An independent fresh-context review** refuted two and weakened three of
  the first interpretations. All are corrected (commit `959ba4a`); the review
  is reproduced in both the findings and the report.

## Decisions for you

| ID | Decision | Options |
|---|---|---|
| D1 | Log fsync cadence | Keep (~1.3 fsync per poll on the reader thread) or time-based (e.g. 5 s) |
| D2 | Dashboard colour pulses | Keep, pulse at 5 Hz, or pulse only the heartbeat glyph |
| D3 | Bar easing | Keep, or snap within one drawn sub-cell |
| D4 | Flow / pressure alert persistence | Add a 2–3 s persistence rule, or leave |
| O-1 | Soot shown as "g" at 0.001 | Keep, or show unitless until verified (V1) |

## Validation status

- 161 automated tests pass (118 at baseline). Smoke tests pass except
  `smoke_test_regime_training`, which fails identically on `bdae72c` because
  the offline trainer needs pandas/scikit-learn from
  `tools/calibration/requirements.txt`.
- Representative journeys replay cleanly through the final pipeline: a
  regeneration drive (7,777 polls), a 97-minute drive (7,732) and an
  all-`CAN ERROR` session (695).
- A final fresh-context code review of `bdae72c..HEAD` found no high-severity
  bugs. It confirmed three low-severity weaknesses in the deferred
  unknown-byte log, now fixed (`2cd88da`), and verified byte-, bit- and
  frame-equivalence of the performance changes independently.
- Needs the car or the Pi: `hardware-validation.md` H1–H7 and catalogue
  V1–V6, in the order given in `deployment-plan.md`.
