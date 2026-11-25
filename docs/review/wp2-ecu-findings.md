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
| Flow-card alert (air error > 20 mg) | **Defect.** 20 mg sits at the median normal error; the card was alert in 43 % of recorded driving. During overrun fuel cut the air target is not regulated: 62 % of fuel-cut polls exceed even the engine's own tolerance. | Alert now uses the delivery-score tolerance max(55 mg, 11 % of target) and only while fuel is injected: 11.3 % of driving. Persistence or steady-target gating is an owner decision (D4). |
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
often (11.3 % of recorded driving instead of 43 %). The debug card
gains a Lambda line and says "interval" instead of "avg". Logs gain a
`lambda` column (decoded CSV) and a `lambdaValue` column (UI CSV), both
appended. The schema confidence values change, and the five constant bytes
now appear in the unknown-byte log. No score, driving state, LED behaviour
or historical value changes. Historical captures were not modified; the
derived evidence is in `data/ecu_evidence.json`.

## 6. Open items

- **O-1 Soot scale.** The dashboard shows the soot index with a "g" suffix at
  0.001 scale. The data cannot confirm grams or percent (V1). Owner decision:
  keep, or show unitless until verified.
- **O-2 D4 alert persistence.** With the corrected, fuel-gated threshold
  the flow card still alerts in 11.3 % of driving, mostly during transients
  (3.4 % with a steady target, per the review). A 2–3 s persistence rule
  would make it an alert about sustained deviation. This is a
  feedback-design choice.
- **O-3** Unknown bytes worth a targeted capture: CC +11, CB +32, CB +33,
  CA +33/34, C9 +29 (catalogue V6).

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
