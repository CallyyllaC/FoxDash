# WP2 — Independent ECU protocol and telemetry investigation

Date 2026-11-25 · Vehicle: PSA SID807, 1.6 HDi, 6-speed manual, FAP with
Eolys additive · Data: 73 raw captures (2026-06-17 … 07-04), 127,599
polls, 2,352 km · Offline only: no live interrogation, no experimental
requests.

The full per-byte record is in `ecu-parameter-catalogue.md`. The numbers
are reproduced by `tools/ecu/analyse.py` into `data/ecu_evidence.json`.

## 1. Method and unavoidable assumptions

1. **Corpus.** `tools/ecu/build_corpus.py` read every `psa_raw_blocks_*`
   capture read-only, kept responses whose stored ISO-TP reassembly was
   `ok`, and stored per-command byte matrices. Three early captures present
   in two backup folders were de-duplicated by name. Lengths were fixed per
   command; none were discarded.
2. **Independent survey first.** `tools/ecu/byte_survey.py` profiled each
   byte with no field-map input: distinct values, change rate, per-bit
   toggle rates and 16-bit carry detection. Structure (16-bit pairs,
   constants, flags, the shared header) was established from this alone.
3. **Physical tests.** Interpretations were then tested against independent
   physics or arithmetic rather than plausibility: speed integral against
   distance counter, gear-ratio clustering, lambda against air/fuel,
   temperature convergence at cold start, exact additive identities, and
   regeneration events against counters.
4. **Comparison.** Only after that was each result compared with the
   existing `FIELD_MAP`, the code history and external sources.

**Assumptions that could not be avoided.** The request set and ISO-TP
framing are taken from the existing reader. I had read the existing
`FIELD_MAP` during WP1 before the independent pass, so the pass was blind
to its conclusions only in method, not in memory. Diesel stoichiometric AFR
is taken as 14.5. Nothing distinguishes the 24-bit distance counter between
"vehicle odometer" and "km since DPF fitted"; both are km.

## 2. Independent results

| # | Result | Evidence | Confidence |
|---|---|---|---|
| E1 | RPM raw, speed in **km/h**, gear byte correct | Six gear clusters 8.5 / 16.3 / 26.8 / 37.9 / 47.4 / 57.7 km/h per 1000 rpm; ∫speed 1,893 km vs counter 1,872 km | Confirmed |
| E2 | 21CB8001 +4 is **exhaust lambda** ×0.001 | Median ratio to air/(fuel×14.5) **1.007** (n = 99,499); 8.000 on fuel cut | High |
| E3 | Fuel (×0.1 mg/stroke) and air (mg/stroke) scales | Same lambda closure; three fields corroborate one another | High |
| E4 | Regenerations are distance-scheduled every **~1000 km** | Both recorded regenerations began ~0.6 km after LastRegen reached 1000 (3.1 and 4.4 min at 0x1C); LastRegen froze at 1000 during them and reset to 0 within two polls of the end. Odometer − LastRegen implies regenerations at 159,479 / 160,482 / 161,480 / 162,482 km. The 1001 field never changes. | High |
| E5 | **Additive remaining + dosed = 940** in every poll | Exact identity; ~4.7 units per 1,000 km | Confirmed (identity) |
| E6 | DPF life left is a km estimate | −2,432 against +2,352 km, but in steps of −120/−240/−320 and +8 | Probable |
| E7 | Two DPF temperature fields are redundant | Rank correlation 1.00, p99 difference ≤ 1 °C | High |
| E8 | 5 V "supplies", alternator reference, oil-level word, additive reference and regen interval are **constants** | 1 distinct value across 127,599 responses | Confirmed |
| E9 | Status bits: clutch, twin brake contacts, oil-pressure warning, regen bits | Conditional shares 0.000 / 1.000 | Confirmed / High |
| E10 | Soot falls substantially on long fast drives without a regeneration | 3,532 → 718 (07-03 16:26), 2,177 → 407 (07-04 01:02) with LastRegen still counting | High (behaviour) |
| E11 | Air-mass tracking error median 16 mg, p90 110 mg while driving, with a second mode near 100 mg | Histogram in `ecu_evidence.json` | Measured |
| E12 | Header RPM/speed/pedal repeated in every block, re-sampled per request | Speed copies equal 71–88 %, RPM median Δ 3–5 rpm | Confirmed |

## 3. Comparison with the existing interpretation

| Field | Existing (before WP2) | WP2 view | Change made |
|---|---|---|---|
| O2mixture (CB +4) | ×0.001, no unit, default confidence | Lambda (High) | Labelled lambda; new `lambda` canonical column, `lambdaValue` snapshot field, debug line |
| Avg10regen (CB +30) | "Average of last 10 regens", default confidence | ≈ the regeneration interval; "average" can be neither confirmed nor refuted while every regeneration fires at 1000 km | Relabelled; "Regen in" footer documented as distance to the next scheduled regeneration |
| FAPdeposits (CB +21) | No unit, no description | Cumulative additive dosed | Description, unit, provisional |
| FAPAdditiveRemain/Vol | mL | Estimate = 940 − dosed | Descriptions (Eolys % = remain/940 kept, now explained) |
| FAPdistance (CB +34) | "FAP life / distance", default | Km counter, 8 km steps (Confirmed unit) | Description, confirmed identity |
| FAPlifeLeft (CB +12) | km→mi | Probable km estimate (stepped) | Description |
| FAPsoot (CB +9) | ×0.001 (shown as g) | Identity probable, **scale unknown** | Description only (display unchanged; see O-1) |
| Supply5V_1..3 (CC +16) | Confirmed / candidate | Constants, not measurements | Confidence → unknown |
| AlternatorProgressiveChargeRef (CC +13) | Candidate | Always 0xFF | Confidence → unknown |
| AirMixerElectrovalve (CA +33) | Candidate (forum offset shifted to AH:AI) | Follows the air-mixer command (r = 0.75); probable identity, scale unverified | Description with evidence; stays candidate |
| InjCntrlV (C9 +29) | Candidate "V-ish" | Unknown (4 values, no relation) | None |
| FilteredAmbientTemp (CC +22) | Provisional "likely filtered ambient" | Not ambient: climbs 17 → 23 °C at steady 16–18 °C outside air | Confidence → candidate; back in the unknown-byte log |
| EngineFuellingMode (C9 +4) | Provisional map | Supported; fuel cut mostly in mode 3 | None (existing caution is right) |
| Everything else in `FIELD_MAP` | — | Consistent with the data | None |

The earlier research holds up well. Of the 92 field definitions, none had a
wrong byte offset, endianness or width, and every scaling that physics can
check (speed, RPM, fuel, air, pressures, temperatures, distances) is
correct. The corrections concern meaning and labelling: one field was
unidentified (lambda), the "average" regen field turned out to be the
~1000 km schedule (or indistinguishable from it), the "filtered ambient"
value is not ambient, and four constants carried measurement labels.

## 4. Rejected interpretations and negative findings

- **Avg10regen as a running average:** not refuted, but not needed. One
  forum owner's app reports "last 10 regens average 596 miles" on another
  car, so the label comes from that app family. On this ECU every
  regeneration fires at 1000 km, so an average and the setpoint coincide.
- **"Filtered ambient" (CC +22) as ambient:** refuted. It climbs during
  trips while outside air is steady.
- **Battery-voltage reading of CA +33/34:** a rank artefact of engine on/off
  (raw/64 ≈ 14.8 either way). The bytes follow the air-mixer command
  instead.
- **5 V supplies as live measurements:** exactly 5000 always.
- **Bits 5–6 of the regen status ("power consumers / regen authorisation"):**
  never set, so there is no evidence either way.
- **21C98001 +29 as injector control voltage:** four values (225–228) with
  no meaningful correlation.
- **Linear lambda closure at very lean conditions:** above λ ≈ 3 the reported
  lambda falls below air/(fuel×14.5) (bin medians 3.9 at 4.6, 4.7 at 5.9).
  Likely sensor non-linearity or small-quantity fuel error. Not a decoding
  fault, but λ above ~3 should be treated as indicative.
- **A/C pressure against refrigerant saturation:** a consistent −2.8 bar
  offset. Not resolvable offline.

## 5. Automotive logic review

| Behaviour | Finding | Action |
|---|---|---|
| Flow-card alert (air error > 20 mg) | **Defect.** 20 mg sits at the median normal error; the card was alert in 43 % of recorded driving. During overrun fuel cut the air target is not regulated: 62 % of fuel-cut polls exceed even FoxDash's own Flow-score tolerance. | Alert now uses the Flow-score tolerance max(55 mg, 11 % of target) and only while fuel is injected: 11.3 % of driving. Persistence or steady-target gating is an owner decision (D4). |
| Pressure-card alert (rail > 160 bar, boost > 220 mbar) | Rail fires in 1.3 % of driving polls, boost 9.6 % (turbo lag during transients). | Unchanged; subjective (D4). |
| DPF PRESSURE state (Δp > 180 below 2,200 rpm or > 230) | Δp tracks exhaust flow (r = 0.97); fired in 0.01 % of running polls. | Justified; unchanged. |
| "Regen in" footer (interval − last) | Previously described as a rough estimate from an "average". The interval is a fixed 1001 km and both regenerations started at 1000 km, so the footer is an accurate countdown to the scheduled regeneration. | Documentation corrected; display unchanged. |
| Confirmed regeneration (status == 0x1C) | 587 polls in exactly two events, each ending with the LastRegen reset. | Justified. |
| BURNING inferred state (soot falling, T > 300 °C) | Passive soot reduction on long drives is real (E10). | Justified. |
| Eolys % = remain / 940 | Consistent with the identity remain = 940 − dosed. It is the ECU's estimate, not a level reading. | Justified; documented. |
| Speed conversion km/h → mph | Confirmed source unit. | Justified. |
| Driving-state lugging thresholds by gear | Gear byte and ratios confirmed. | Justified. |
| Thermal alerts (coolant > 105 °C) | Recorded maximum 98 °C, so never exercised. | Unchanged. |
| Battery alerts (< 11.8 / 12.4, > 15 V) | 12.2 V engine off, 14.5 V running. | Justified. |
| Header fallback | RPM/speed missing whenever 21CC8001 failed, although four copies exist. | RPM/speed fall back (gear still needs 21CC8001, so scoring stays withheld). |

**Downstream effects of the changes.** The flow-card alert lights far less
often (11.3 % of recorded driving instead of 43 %). Logs gain appended
columns (`lambda` in the decoded CSV; `lambdaValue`, `lambdaReady` and the
fuel-use fields in the UI CSV, §5d). The schema confidence values change, and
the constant bytes now appear in the unknown-byte log. Historical captures
were not modified; the derived evidence is in `data/ecu_evidence.json`
and `data/score_review.json`.

### 5a. Flow-card threshold (documented for owner decision D4)

| | Calculation | Source |
|---|---|---|
| **Original** | Alert when \|measured − target air mass\| > **20 mg/stroke**, always | Fixed constant in `app.py` |
| **Replacement** | Alert when \|measured − target\| > **max(55 mg, 11 % of target)** **and fuel is being injected** (injected quantity > 0) | The air tolerance of FoxDash's own calibrated **Flow** efficiency score (`telemetry_calibration.score_flow_efficiency`). The ECU publishes no tolerance of its own; this is FoxDash's, chosen so the card and the score agree. |

**Why the fuel-injection condition.** During overrun fuel cut the engine
burns no fuel and the ECU is not regulating air mass to its target (the
target drops while the engine still pumps air). 62 % of fuel-cut polls
exceed even the tolerance, which reflects the engine pumping air, not a
deviation the driver caused or should see. Requested-versus-actual feedback
while fuelling is untouched and immediate.

**Representative recorded examples** (2026-07-03):

| Situation | Old alert | New alert | rpm | km/h | Pedal | Fuel | Air / target (error) | Tolerance | Share of driving |
|---|---|---|---|---|---|---|---|---|---|
| Steady cruise, small deviation | **on** | off | 1,434 | 83 | 23 % | 14.3 mg | 309 / 332 (−23) | 55 | 4.4 % |
| Overrun fuel cut | **on** | off | 894 | 19 | 0 % | 0.0 mg | 377 / 215 (+162) | 55 | 1.1 % |
| Hard acceleration, air behind target | on | **on** | 1,702 | 27 | 84 % | 32.3 mg | 557 / 805 (−248) | 88 | 0.3 % |
| Lift-off still fuelled, air above target | on | **on** | 1,087 | 41 | 0 % | 1.2 mg | 367 / 230 (+137) | 55 | 2.1 % |
| Well-tracked cruise | off | off | 2,073 | 120 | 65 % | 10.1 mg | 303 / 297 (+6) | 55 | 47.2 % |

In the hard-acceleration row the boost card also lights (boost −886 mbar
behind request). That is the intended immediate "turbo is catching up"
feedback (D4), and it is unchanged.

### 5b. Dashboard changes from the WP2 findings

| Change | Rationale | Normal view / debug |
|---|---|---|
| **Lambda replaces the AirMix row** in Flow / Exhaust | Lambda is a confirmed new measurement. The air mixer reads 0 % in 99.5 % of running polls; it still lights the card when it misses its target and stays in the debug view. Lean running is normal for a diesel, so lambda carries no warning colour. | Normal: number, "fuel cut", ">8.0", "warm-up", "--" |
| **Lambda warm-up** | After every start the ECU reports a fixed default (1.03–1.05; raw O₂ signal ~2026) until the sensor first responds (median 5 s, up to 151 s over 81 starts); readings then converge on air/fuel over 34–284 s from a cold start. Masked readings agree with air/fuel only 29 % of the time, ready ones 96.5 %. The raw value is still logged. | Normal: "warm-up" |
| ~~Economy replaces the session acceleration range~~ **Reversed 2026-11-26** | The cluster already shows instantaneous and trip mpg. The Driver card keeps its acceleration/deceleration range; fuel use is L/h only, in debug and logs (§5d). | Normal: Acceleration (original); debug: fuel line |
| **Regeneration countdown** kept with "~" | Regenerations are distance-scheduled (~1000 km) but other triggers may exist; still shown as an estimate | Normal |
| **Eolys "~%" and DPF life "~k mi"** | Both are ECU estimates (remaining = 940 − dosed; life moves in ~120 km steps) | Normal |
| **Additive wording** | "dosed since reset" instead of physical "deposits" | Debug |
| Filtered "ambient" and the four constants | Not on the normal dashboard (checked); labels corrected in the field map | — |
| Ambient (external) temperature | Kept; may heat-soak after short stops (documented) | Normal |
| Considered, not added | Oil-pressure warning bits (duplicated by the instrument cluster); DPF restriction (Δp/flow; weak relation to the soot estimate); MAP replacement (absolute boost is redundant with Boost, but no better measurement needs the slot) | — |

Before-and-after screenshots of seven recorded moments are in
`screens/before/` and `screens/after/`, and shown in the ECU report.

### 5c. Scores and derived metrics

See `wp2-score-review.md`. One defect was fixed: no "shift up" cue during
overrun fuel cut (7,286 polls). Every score is otherwise identical on all
127,599 recorded polls.

### 5d. Fuel use: calculated, because the ECU reports none (owner revision 2026-11-26)

The owner reversed the Economy row. The instrument cluster already shows
instantaneous and trip mpg, so FoxDash should not spend a Driver-card row on
it. The session acceleration/deceleration range is back in its original
place (`d2f6371`). Fuel use stays in the debug view and the logs, in one
unit whatever the road speed:

| Field (UI log) | Meaning |
|---|---|
| `fuelRate_lph` | Instantaneous, L/h; 0 on overrun fuel cut, never switched to mpg or L/100 km |
| `fuelRateAvg_lph` | Journey litres ÷ engine-running hours; blank for the first minute |
| `journeyFuel_l` | Journey total, litres; also written to the session notes at close |
| `journeyDistance_km`, `journeyRunTime_s` | Integrated over the same intervals as the fuel, so L/100 km = fuel ÷ km × 100 and mpg = 282.481 ÷ that can be worked out later, for the journey or any window of the log |

The earlier `economyInstant_mpg`, `economyTrip_mpg`, `tripFuel_l` and
`tripDistance_mi` columns are gone. They were added in this programme and
never deployed. Debug line: `Fuel  2.87 L/h | journey avg 3.89 L/h | used
6.42 L`. On the two 117 km recorded journeys: 6.42 L and 6.46 L, journey
averages 3.9 and 4.0 L/h, i.e. 5.47 and 5.50 L/100 km afterwards. Scores
are unchanged: fuel use never fed them.

**Is there a directly reported fuel parameter?** FoxDash only ever polled
the five PSA blocks 21C9–21CD (no standard OBD fuel-rate PID was ever
requested). `tools/ecu/fuel_and_distance.py` tests every byte and 16-bit
word in all five (209 fields) for each way a fuel value could appear:

| Kind | Test | Best candidates | Result |
|---|---|---|---|
| Instantaneous rate (mg/s, L/h) | Follows injFlow × rpm better than injFlow or rpm alone | C9 +14 injected quantity (r 0.962, an input); CA +6/+8 boost pressures (0.947 / 0.913); CA +37 air-mass target (0.903) | **None.** The best gain over the inputs is +0.09, from a known boost pressure, not a fuel quantity |
| Economy (L/100 km, km/L) | Follows rate ÷ speed or its inverse while moving | injFlow itself (r 0.75); lambda vs km/L (0.675) | **None** |
| Cumulative fuel counter | Only counts up within a journey; growth per capture follows fuel burnt | CB +34/35 distance counter (r 0.997 with fuel *and* with km); CB +28 km since regeneration | **None.** The only counters are distance counters; their growth follows km exactly as much as fuel |

The additive-dosed counter (CB +21) moves only at refuelling, in 1 mL
steps. It follows fuel *added*, not burnt, and is far too coarse to measure
consumption. FoxDash's figure therefore remains a calculation from the
injected quantity, with the ±1.5 % density assumption (H11 calibrates it
against fill-ups).

### 5e. Distance counter against the odometer

The owner reads 105,000–107,000 mi (169,000–172,200 km) on the cluster on
2026-11-26.

| | km | mi |
|---|---|---|
| Counter, first capture (file date 17 Jun 2026) | 160,344 | 99,633 |
| Counter, last capture (file date 4 Jul 2026) | 162,696 | 101,094 |
| Owner's odometer, 26 Nov 2026 | 169,000–172,200 | 105,000–107,000 |
| Driven since the last capture, if the counter is the odometer | 6,304–9,504 | 3,917–5,906 |

- **Dates.** File dates are not reliable across captures (§7): on "21 June"
  six ~117 km journeys run back-to-back, each starting as the previous one
  ends, which is the Pi resuming a saved clock at boot. That clock can only
  lag, so the last capture was on or after 4 July: at most 145 days ago.
  The difference needs ≥ 43–66 km a day since then (≥ 16,000–24,000 km a
  year), ordinary use for a car that does 117 km runs.
- **Alternatives ruled out.** In miles the counter would already read
  162,696 mi, 55,000 above the cluster. Counting from a replacement DPF, it
  would sit far below the odometer.
- **Conclusion.** The value is consistent with the vehicle odometer in km,
  with 8 km steps. A counter since an original, never-replaced DPF would
  read the same, so this is "consistent", not confirmed. V3 now has a sharp
  test: note the cluster odometer and the logged `fapDistance_mi` at the
  same moment. They should agree to within ~5 mi.
- **DPF life end-point.** DPF life left + this counter = **175,900 km**
  (175,664–176,120, i.e. within the 120 km life steps) in every capture. The
  ECU's life estimate counts down 1:1 toward a fixed point at ~175,900 km
  (~109,300 mi). If the counter is the odometer, today's reading leaves
  about **3,700–6,900 km (2,300–4,300 mi)** on that estimate. What the ECU
  does when it reaches zero (a service warning, an additive or filter
  service) is not in the data. The dashboard footer already shows the
  figure with "~".

Evidence: `data/fuel_distance.json`.

## 6. Open items

- **O-1 Soot unit (owner: retain).** Grams at 0.001 is retained and now
  supported by the accumulation-rate analysis in the catalogue. Percent of
  capacity remains an untested alternative (V1).
- **O-2 D4 (owner: rejected).** No persistence or smoothing; immediate
  deviation feedback is intended.
- **O-4 Distance counter (V3).** Consistent with the odometer (§5e); one
  side-by-side reading confirms it. The DPF life estimate ends at ~175,900 km
  on this counter.
- **O-3** Unknown bytes worth a targeted capture: CC +11, CB +32, CB +33,
  CA +33/34 scale, C9 +29 (catalogue V6).

## 7. Data caveats found by the review

- **Timestamps across captures are not comparable.** There are 40 pairwise
  time overlaps between captures that record different drives. This fits
  the Pi restoring an old saved clock at each boot. Timestamps are valid
  only within a capture; order captures by the distance counter (as
  `analyse.py` now does).
- **Coverage gaps:** no data for distance counter 161,096 to 161,496 km
  (where one regeneration happened), nor for 162,128–162,136 and
  162,392–162,440. 23 of the 73 capture files have no poll where all five
  requests answered.
- **Lambda with the engine off** reads fixed defaults (1.03 or ~1.75) and is
  excluded from every analysis.
- **The 0x1C phase lasts only 3–4 minutes.** It may be one sub-phase of a
  longer regeneration strategy.

## 8. Independent review

A fresh-context reviewer tried to refute claims 1–10 directly from the
corpus (scripts kept with the analysis scratch work).

| Claim | Verdict | Effect on this report |
|---|---|---|
| RPM, km/h, km counter, gear | Survives. Distance per counter step is 8.053 ± 0.018 km per 8 counts (n = 201). | None |
| Lambda | Survives, moderate. The median ratio depends on the stoichiometric value (1.001 at 14.3, 1.029 at 14.7); the 10–90 % band is 0.78–1.10. | Wording notes the stoich assumption |
| 1001 = interval, not average | Weakened: the data cannot separate the two | Corrected above; label hedged |
| Additive identity | Survives | None |
| Life left as countdown | Weakened: stepped estimate | Downgraded to Probable |
| 5 V / 0xFF constants | Survives | None |
| CA +33 unrelated to air mixer | **Refuted.** r = 0.75; rest 948–955, rises with command. | Rejection withdrawn (code, catalogue, report) |
| CC +3 bits | Bits 0–2 survive; bit 4 is a permit-style flag | Catalogue wording |
| CC +22 lags ambient | **Refuted** as lagging; "not ambient" survives | Downgraded to candidate |
| Flow-alert thresholds | 20 mg critique survives; tolerance alone still flags 62 % of fuel-cut polls | Alert now also requires fuel > 0 |

## 9. Hardware and external validation

See the catalogue's "Validation still needed" (V1–V6). Together with
`hardware-validation.md`, that is check H8.
