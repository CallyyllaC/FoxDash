# FoxDash engineering and ECU review — consolidated summary

Updated 2026-11-26 after the owner-decision phase · baseline `bdae72c` · all
work local, nothing deployed or pushed.

| | Report | Detail |
|---|---|---|
| WP1 | [Engineering review](wp1-engineering-report.html) (published privately: https://claude.ai/artifact/PUbv97RNw9hVHbxan4eee1) | `wp1-findings.md` |
| WP2 | [ECU investigation](wp2-ecu-report.html) (published privately: https://claude.ai/artifact/7s7aJxA8CVuPcRRAm1hkVe) | `wp2-ecu-findings.md`, `ecu-parameter-catalogue.md`, `wp2-score-review.md` |
| Screens | `screens/before/`, `screens/after/` | Seven recorded moments at 100 × 30 |
| Pi | [Deployment plan](deployment-plan.md) | `hardware-validation.md` (H1–H14) |
| Ledger | [Programme ledger](PROGRAMME.md) | Commits, statuses, reproduction commands |

## Owner decisions, as implemented

| ID | Ruling | Result |
|---|---|---|
| D1 | 5 s time-based fsync | Background syncer; forced sync of every stream, summary file and the directory at close. Reader-thread logging −54 % against the previous build; 0 fsyncs on the ECU reader thread. Up to ~5 s of rows at risk on an unexpected power loss. |
| D2 | Keep pulses | Unchanged |
| D3 | Snap within one drawn cell, if worth it | Accepted on the evidence: refresh −36 %, UI thread −10.6 %. 6.8 % of frames differ, each by one cell on ≤ 3 bars for ≤ 0.3 s. |
| D4 | No persistence or smoothing | Nothing added; immediacy tested. Flow threshold before/after, source, fuel gating and recorded examples documented (`wp2-ecu-findings.md` §5a). |
| O-1 | Keep inferred units | Confirmed / inferred / unknown class for each unit. Soot g×0.001 is supported: 13–65 mg/km accumulation; g×0.01 or g/L are less plausible. |

## ECU-driven dashboard changes

- **Lambda** replaces AirMix in Flow / Exhaust. The mixer reads 0 % in
  99.5 % of running polls; it still lights the card and stays in debug.
  States: value, "fuel cut", ">8.0", "warm-up", "--". There is no warning
  colour, because lean running is normal.
- **Driver card unchanged** (owner revision, 26 Nov): the acceleration /
  deceleration range stays, because the cluster already shows mpg. Fuel use
  is in the debug view and logs in L/h only: instantaneous, journey average,
  and journey litres (also in the session notes). Distance and running time
  are logged alongside, so mpg or L/100 km can be worked out afterwards.
- **"~"** marks the Eolys % and DPF life as ECU estimates. The regen
  countdown is kept and documented as distance-scheduled.
- **Cue fix:** "Good lift" instead of "Shift up" during fuel-cut engine
  braking (7,286 recorded polls).
- Not on the normal dashboard, and checked: the misread "filtered ambient"
  and the four constants.

## Fuel parameters and the distance counter

- **No ECU fuel value.** All 209 byte/word fields of the five polled
  responses were tested. None reports a fuel rate, an economy figure or a
  fuel-used counter, so FoxDash's figure stays a calculation from the
  injected quantity (`wp2-ecu-findings.md` §5d).
- **Distance counter vs odometer.** The last capture reads 162,696 km. Your
  169,000–172,200 km today needs ≥ 43–66 km/day since then. It isn't miles
  and isn't a replacement-DPF count, so it is consistent with the odometer
  (one side-by-side reading confirms it, V3).
- **DPF life.** The ECU's DPF life estimate counts down to ~175,900 km on
  this counter: roughly 3,700–6,900 km (2,300–4,300 mi) left from today's
  odometer. What happens at zero isn't in the data (§5e).

## Score review

Every recorded poll (127,599) was re-scored by both builds. Efficiency,
mood, engine demand, driving state and mood state are identical everywhere;
only the fuel-cut cue changed.

- Engine demand is effectively injected fuel (r 0.964): kept.
- The DPF Δp strain penalty mainly re-penalises high flow: documented and
  kept (no clogged-filter data to calibrate a replacement).
- Lambda and fuel-per-km are not used in scores: lambda is shown, fuel
  use is logged, with the reasons in `wp2-score-review.md`.

## Performance: final build vs `bdae72c`

Desktop, median of three interleaved runs on a 96-minute recorded journey;
not Pi measurements.

| | Before | After | Change |
|---|---|---|---|
| Telemetry pipeline CPU | 3.69 s | 2.05 s | −44 % |
| Logging per poll (reader thread) | 1,359 µs | 475 µs | −65 % (p95 −74 %) |
| fsync on the reader thread | 1.57 / poll | 0 | −100 % |
| LED worker tick | 74 µs | 24 µs | −67 % |
| `refresh_dashboard` | 1.66 ms | 1.05 ms | −37 % |
| UI thread per tick | 5.09 ms | 4.44 ms | −13 % |

## Validation

- 180 automated tests pass (118 at baseline). All smoke tests pass;
  `smoke_test_regime_training` passes with its declared dependencies
  (pandas 3.1.1, scikit-learn 1.9.1) and now reports a clear skip without
  them.
- Recorded journeys replay cleanly through the final pipeline: a
  regeneration drive (7,777 polls), a 97-minute drive (7,732) and an
  all-`CAN ERROR` session (695).
- Two independent fresh-context code reviews found no high- or
  medium-severity issues. Six low-severity items were fixed (`2cd88da`,
  `4ad44eb`).

## Remaining uncertainties and decisions for you

| Item | Status |
|---|---|
| Pi-side behaviour (CPU, poll rate, silent-ECU recovery, readability of the new rows, lambda warm-up, fuel use vs fill-ups, D1 durability) | Hardware checks H1–H14, in the order in `deployment-plan.md` |
| Soot unit: grams vs percent of capacity | Grams retained; one Diagbox/FAP-app reading would settle it (V1) |
| A/C pressure ~2.8 bar below refrigerant saturation | Gauge check (V2) |
| Distance counter: consistent with the odometer | One side-by-side reading with the cluster (V3) |
| Fuel use relies on an assumed diesel density (0.835 kg/L, ±1.5 %) | H11 will calibrate it if needed |
| Unidentified bytes: CC +11, CB +32/+33, CA +33/34 scale, C9 +29 | Targeted captures (V6) |
| Replacing MAP (redundant with Boost) | Left as is; no better measurement needs the slot. Yours to decide if wanted. |
