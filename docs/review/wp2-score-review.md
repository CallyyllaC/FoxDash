# Score and derived-metric review against the WP2 ECU catalogue

2026-11-25. Every recorded poll (127,599) was re-scored by the original
build (`bdae72c`) and the current build with `tools/ecu/score_replay.py`.
The evidence is in `data/score_review.json`, produced by
`tools/ecu/score_review.py`.

## 1. Inventory: inputs, weights, thresholds, meaning

Scores are produced in two layers. `telemetry_engine` (pass 1) derives
proxies, states and some sub-scores. `telemetry_calibration` (pass 2,
`CalibratedTelemetryEngine`) recomputes the user-visible economy, strain,
delivery and guidance values.

| Output | Inputs | Weighting / thresholds | Intended meaning |
|---|---|---|---|
| **Engine demand** (pass 2) | injected fuel (0–65 mg) 0.30, boost target (0–1500 mbar) 0.25, rail target (200–1700 bar) 0.20, fuel regulator % 0.15, absolute load 0.10 | Weighted mean of 0–100 normalised inputs | Requested/delivered engine effort, independent of pedal (the speed limiter holds the pedal high) |
| **Absolute load** (pass 1) | measured air 0.30, actual boost 0.25, injected fuel 0.25, actual rail 0.10, rpm 0.10 | Weighted mean | Actual delivered load |
| **Efficiency** | operating zone 1.0, load 1.6, thermal 0.7, flow 0.8 | Weighted mean | Fuel-economy quality of the current operating point |
| · Operating zone | rpm, demand, gear, state | 97 inside a demand-dependent ideal rpm band (1250–2100 rpm at < 15 % demand up to 1800–2850 at > 55 %); penalties below/above, for low-gear high rpm, > 3500/4000 rpm; coasting 94, engine braking 90; capped when lugging | Is the requested power being made at an efficient rpm |
| · Load | demand | Piecewise 98 → 32 as demand rises 8 → 70 %+; ≤ 62 stationary | Economy cost of the effort asked for |
| · Thermal | coolant, heat soak, intake temperature | 92 at 75–95 °C; lower when cold or hot | Warm engines are efficient |
| · Flow | boost/rail/air tracking errors, EGR and mixer errors | Penalties beyond max(75 mbar, 11 %), max(45 bar, 4.5 %), max(55 mg, 11 %) of target, scaled by demand | Actuators delivering what the ECU requests |
| **Mood** | thermal comfort 1.0, strain 1.4, delivery 1.2, electrical 0.4 | Weighted mean, then labels with 1 s dwell and hysteresis; overrides for DPF pressure, hot, lugging, cold, warming | Mechanical comfort of the car |
| · Strain | demand, absolute load, rpm, state, DPF Δp | −0.28/point of demand > 25; −0.18/point of absolute load > 65; lugging penalties; engine braking > 3000 rpm; > 3700 rpm; **Δp > 150 mbar: up to −24** | Mechanical stress |
| · Delivery | same tracking errors as Flow | Penalties beyond max(80 mbar, 11.5 %), max(48 bar, 4.8 %), max(58 mg, 11.5 %) | Engine doing what it is asked |
| · Electrical | battery, poll success | −45 < 11.8 V, −20 < 12.4 V, −30 > 15 V; −0.6/point of lost polls | Supply health |
| **Driving state** | rpm, speed, pedal, demand, absolute load, boost target, gear, clutch/brake bits, acceleration | Brake/clutch first; coasting/engine braking when moving with pedal ≤ 7 %; lugging when low rpm for the gear with demand ≥ 35 %, load ≥ 30 % and boost target ≥ 300 mbar or acceleration, persisting 1 s | What the driver and drivetrain are doing |
| **Guidance** | demand, rpm, gear, speed, state | Target rpm rises with demand (1450 → 2470); correction clamp ±0.75; lugging +1; high-rpm low-gear/low-load negatives; engine braking > 2200 rpm negative | Signed "fewer / more revs" cue; LED marker position |
| **Driving tip** | connection, telemetry validity, battery, thermal, DPF, state, guidance reason, scores | Priority list: OBD, incomplete telemetry, low voltage, hot, DPF pressure, lugging, cold, high rpm, coasting, happy path | One concise cue |
| **DPF state** | soot trend (10 min), DPF temperature, Δp, confirmed regen status | PRESSURE: Δp > 180 below 2200 rpm or > 230; REGEN: status 0x1C; COLD < 180 °C; BURNING: soot falling above 300 °C; CLIMBING; HOT > 430 °C | Exhaust after-treatment status |
| **LED bar** | efficiency (colour), mood (width), guidance (marker), confirmed regen (amber), ambient (brightness) | Fixed transfer curves | Peripheral summary of the above |

## 2. Findings

| # | Question | Evidence | Outcome |
|---|---|---|---|
| S1 | Is engine demand an estimate that a direct ECU measurement could replace? | Demand correlates **0.964** with injected fuel quantity; its inputs inter-correlate 0.67–0.94 | **Retained.** It is effectively the injected quantity already. Because it is a weighted mean, the correlated inputs are not double-counted. Using fuel alone changes nothing measurable. |
| S2 | Do Efficiency and Mood double-count tracking errors? | Flow vs Delivery r = 0.855 | **Retained by design.** They sit in different scores (economy vs mechanical delivery); neither counts them twice. |
| S3 | Does the DPF Δp strain penalty measure filter condition? | Δp > 150 mbar in 1.37 % of running polls, at **3.4×** median exhaust flow but only **1.44×** median restriction; Δp vs flow r = 0.969 | **Documented, retained.** It mostly re-penalises high load. A flow-normalised restriction would describe the filter better, but it tracks the soot estimate only weakly (r 0.19 / 0.27) and no clogged-filter data exists to set a threshold. |
| S4 | Do corrected interpretations invalidate any feedback? | During fuel-cut engine braking the cue was "Shift up. These revs are not earning their keep." in **7,286 polls (5.7 %)**, and the LED marker said "fewer revs" in 798 | **Fixed** (`2a5bfff`). Fuel-cut engine braking is neutral with the "good lift" cue. Fuelled engine braking and the > 3000 rpm strain penalty are unchanged. |
| S5 | Does lambda improve any score or classification? | λ vs demand −0.49, vs efficiency −0.003, vs strain +0.24; λ = 8.000 already equals fuel = 0 (95 %), which the injected quantity gives directly | **Rejected for scoring.** No evidence links lambda thresholds to economy or stress on this engine, and lean running is normal. It is shown as a measurement (dashboard). |
| S6 | Should measured fuel per km replace the load-efficiency estimate? | Fuel rate from injected quantity validated at 5.52 L/100 km over 117 km | **Rejected for scoring.** Instantaneous fuel per km rewards coasting and punishes any acceleration regardless of technique. The banded score judges how efficiently requested power is produced. Fuel use is logged in L/h with journey totals and shown in the debug view; the cluster already displays economy (owner revision 2026-11-26). |
| S7 | Is driving-state classification consistent with fuel cut? | Fuel cut: 88 % of engine-braking, 43 % of coasting, 2.5 % of cruise polls | **Retained.** States describe driver and drivetrain; fuel cut is now used where it matters (S4). |
| S8 | Are DPF assessments supported? | Regen = 0x1C confirmed (two events); passive soot burn observed (BURNING); PRESSURE fires in 0.01 % of polls | **Retained.** |
| S9 | Thermal feedback | Recorded coolant ≤ 98 °C; "external" temperature heat-soaks after short stops, so heat soak can be underestimated just after a restart | **Retained**, limitation recorded |
| S10 | Electrical | 12.2 V off, 14.5 V running | **Retained.** |

## 3. Validation (original vs revised, all recorded polls)

| Scenario | Polls | Efficiency median (base → new) | Mood median | Cue changed | Guidance changed |
|---|---|---|---|---|---|
| Economical cruising | 5,223 | 89.7 → 89.7 | 95.6 → 95.6 | 0 % | 0 % |
| Aggressive acceleration | 19,343 | 86.3 → 86.3 | 95.0 → 95.0 | 0 % | 0 % |
| Idle | 5,974 | 71.1 → 71.1 | 95.5 → 95.5 | 0 % | 0 % |
| Cold start idle | 698 | 65.9 → 65.9 | 85.2 → 85.2 | 0 % | 0 % |
| Engine braking / fuel cut | 21,284 | 92.7 → 92.7 | 95.9 → 95.9 | 34.2 % | 4.1 % |
| Sustained high load | 7,664 | 68.2 → 68.2 | 90.5 → 90.5 | 0 % | 0 % |
| DPF regeneration | 587 | 89.3 → 89.3 | 94.8 → 94.8 | 1.9 % | 0.7 % |
| Missing / invalid telemetry | 0 recorded | — | — | — | — |

Efficiency, mood, demand, driving state and mood state are identical on
every recorded poll. Only the engine-braking guidance changed. Missing
telemetry never occurs in the recordings; it is covered by synthetic tests
(`tests/test_runtime_resilience.py`, `tests/test_ecu_wp2.py`) and the
"21CC8001 missing" screenshot.

Aggressive driving still produces immediate feedback. The boost, rail and
air deviation colours, the card alerts and the strain penalties are
unchanged (D4), as is the guidance outside fuel cut.
