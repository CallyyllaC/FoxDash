# ECU parameter catalogue — PSA SID807 (1.6 HDi), FoxDash request set

Compiled 2026-11-25 by the WP2 investigation from 127,599 recorded polls in
73 captures (2026-06-17 … 07-04; 127,552 polls where all five requests
answered). It covers about 27 hours of engine time and 2,352 km.

Every figure can be reproduced with `tools/ecu/build_corpus.py` →
`tools/ecu/analyse.py` (output `docs/review/data/ecu_evidence.json`) and
the exploratory scripts described in `wp2-ecu-findings.md`.

**Conventions.** Offsets are 0-based into the response body after the
`61 FF` bytes. All multi-byte values are big-endian unsigned; no signed field
was found. Responses are ISO-TP from CAN ID 0x688 to requests on 0x6A8, with
fixed body lengths: 21C98001 = 44 bytes, 21CA8001 = 44, 21CB8001 = 37,
21CC8001 = 29, 21CD8001 = 15 (no length variation in 643,548 responses).

**Confidence.** **Confirmed:** strong direct evidence (an independent physical
quantity or exact arithmetic identity). **High:** consistent evidence across
many journeys. **Probable:** persuasive with open questions. **Candidate:**
correlation or pattern only. **Unknown:** insufficient evidence.
**Rejected:** previous interpretation contradicted.

"Existing" refers to `FIELD_MAP` at `bdae72c` before WP2. A **bold**
confidence means the WP2 view differs from the existing label.

## Header (all five blocks) — HDR

| Bytes | Type / scale | Range | Interpretation | Evidence | Existing | Confidence |
|---|---|---|---|---|---|---|
| 0–1 | u16, ×1 | 0–4,068 | Engine speed, rpm | Idle 749–831 rpm stationary; six tight gear-ratio clusters (below) | RPM | Confirmed |
| 2 | u8, km/h | 0–130 | Vehicle speed, km/h (the code converts to mph) | ∫speed = 1,893 km vs distance counter 1,872 km (0.989, counter in 8 km steps); gear clusters | Speed (km/h→mph) | Confirmed |
| 3 (C9, CA, CB) | u8, % | 0–100 | Accelerator pedal mirror | Equals 21CC8001 +8 in 80–89 % of polls (time skew); ρ = 0.96 | DriverDemandMirror | Confirmed |

The copies are re-sampled per request. Speed copies match 21CC8001 exactly
in 71–88 % of polls; RPM copies differ by a median 3–5 rpm, reflecting the
~100 ms between requests. RPM and speed now fall back to these copies when
21CC8001 is missing.

## 21C98001 — fuel / rail / injection

| +Off | Type / scale | Range | Interpretation | Evidence and contradictions | Existing | Confidence |
|---|---|---|---|---|---|---|
| 4 | u8 enum | 0–5 | Fuelling mode: 1 = stopped (rpm 0, n = 2,717), 2 = overrun/low fuel (λ = 8 in 49 %), 3 = normal (n = 120,199), 4 = high load (fuel median 48.9 mg, pedal 71 %), 0/5 = transients (n = 3) | Fuel cut occurs mostly in mode 3 (20,482 of 21,359 polls), so mode alone does not indicate fuel cut | EngineFuellingMode | Probable (existing provisional label correct) |
| 5–8, 24–27, 30, 40–43 | — | 0xFF | Unused / padding | Constant in every response | — | Unknown (constant) |
| 9 | u8, % | 0–38 | Fuel-flow regulator duty | ρ = 0.68 with rail pressure and fuel quantity | FuelFlowReg | Probable |
| 10–11 | u16, bar | 0–1,566 | Rail pressure target | Tracks 12–13 with r = 0.995 | FuelPressInstr | High |
| 12–13 | u16, bar | 0–1,575 | Rail pressure measured | Median tracking error 1 bar; idle ~330 bar | FuelPress | High |
| 14–15 | u16 ×0.1, mg/stroke | 0–55.3 | Injected fuel quantity | Lambda cross-check (CB +4 against air/(fuel×14.5)) gives median ratio 1.007, which fixes this scale | InjectedFlowMeasured | **High** (was confirmed, unit "mg/str?") |
| 16–23 | 4×u16, (raw−32768)/512 | −10.3…+21.0 | Per-cylinder flow corrections | Centred on 0x8000; unchanged by WP2 | Inj1..4FlowCorr | Probable (existing) |
| 28 | u8, −50 °C | 16–52 | Fuel temperature | Matches coolant, intake and ambient within 1–5 °C at 24 cold starts | FuelTemp | High |
| 29 | u8 | 225–228 | Unknown; 4 values, weak correlations (ρ ≤ 0.28) | "Injector control voltage" not supported or refuted | InjCntrlV | Candidate → Unknown |
| 31 | u8 | 0x01 | Constant | — | — | Unknown |
| 32–39 | 4×u16, ×0.001 ms | 0–3.48 ms | Injection duration (cylinder order 1, 3, 4, 2) | 0 when fuel = 0; ~1.05 ms at 4–6 mg (330 bar), 1.08 ms at 20–25 mg (958 bar), 1.81 ms at 40–50 mg (1,175 bar): consistent with rail pressure; ρ = 0.84 with fuel | InjectionDurationCyl* | High |

## 21CA8001 — air / turbo / EGR

| +Off | Type / scale | Range | Interpretation | Evidence and contradictions | Existing | Confidence |
|---|---|---|---|---|---|---|
| 4 | u8, −50 °C | 16–56 | Air-flow-meter temperature | Cold-start agreement | AirFlowSensorTemp | High |
| 5 | u8, −50 °C | 16–59 | Manifold air temperature | Cold-start agreement | AirManifoldTemp | High |
| 6–7 | u16, mbar abs | 922–2,600 | Boost pressure target | Tracks 8–9 (r = 0.92) | TurboInstr | High |
| 8–9 | u16, mbar abs | 682–2,645 (sub-atmospheric minima are brief transients) | Boost pressure measured | Engine off: reads atmospheric −3 mbar (n = 2,660) | TurboPress | Confirmed |
| 10–11 | u16, mbar | 1,000–1,030 | Atmospheric pressure | Plausible range; carry ratio 1.00 | AtmosphPress | High |
| 12 / 13 | u8, % | 0–100 | VGT vane target / feedback | Median error 0, p90 2 | TurboVane* | High |
| 14–15, 19, 26–31, 36, 41–42 | — | 0xFF | Unused | Constant | — | Unknown (constant) |
| 16 / 17 | u8, % | 0–100 | Air-mixer flap target / feedback | Rarely non-zero; r = 0.98 | AirMixer* | High |
| 18, 25, 43 | — | 0x00 | Unused | Constant | — | Unknown (constant) |
| 20 / 21 | u8, % | 0–63 | EGR position target / feedback | Median error 0, p90 2 | EGRposInstr / EGRpos | High |
| 22–23 | u16 ×0.1 −100 | −41…+87 | EGR controller output | ρ = 0.67 with EGR feedback | EGRControlOutput | Probable (existing) |
| 24 | u8, % | 0 / 100 | EGR cooler bypass command | Binary | EGRCoolerBypassTarget | High |
| 32 | u8, −50 °C | 16–43 | "External" temperature | Equals other temperatures at a cold start, but after a short stop it starts warm and cools (41 → 27 °C, 36 → 27 °C), which looks like heat soak. It may be an intake or under-bonnet air sensor rather than true outside air. | ExternalTemp | Probable (temperature); location unverified |
| 33–34 | u16 | 948–1,971 | Air-mixer electrovalve drive. At rest (mixer command 0, 99 % of polls) 948–955 raw; median 1,036 / 1,092 / 1,155 raw at 1–29 / 30–69 / 70–100 % command; r = 0.75 with the command; rises in the same poll. The ×0.1 −100 % scale is unverified. (An early WP2 draft wrongly rejected this; the independent review refuted that, see `wp2-ecu-findings.md` §8.) | — | AirMixerElectrovalve (candidate) | Probable (identity), scale unknown |
| 35 | u8, % | 0–100 | Second turbo actuator signal | ρ = 0.74 with vane target | TurboValve | Candidate (existing) |
| 37–38 | u16, mg/stroke | 190–1,057 | Air mass target | Lambda cross-check | AirMassTarget | High |
| 39–40 | u16, mg/stroke | 43–957 | Air mass measured | Lambda cross-check (median 1.007) | AirMassMeasured | High |

## 21CB8001 — DPF / additive / exhaust

| +Off | Type / scale | Range | Interpretation | Evidence and contradictions | Existing | Confidence |
|---|---|---|---|---|---|---|
| 4–5 | u16 ×0.001 | 0.927–8.000 | **Exhaust lambda** | Median ratio to air/(fuel×14.5) 1.007, IQR 0.92–1.05, r = 0.82 over 99,499 running polls. 8.000 is the saturation value: 95 % of fuel-cut polls read 8.000 and 88 % of 8.000 polls have zero fuel. Agreement is best below λ ≈ 3; at very light load the measured λ falls below the air/fuel estimate. | O2mixture (no unit) | **High** |
| 6 | u8, % | 3–99 | O₂-sensor heater duty | ρ = −0.55 with battery voltage, as voltage-compensated heating would show | O2heating | Candidate → Probable |
| 7–8 | u16 | 1,792–4,863 | Raw O₂-sensor signal | Rank correlation 0.99 with lambda; the mV unit is unverified | O2SensorSignal_mV | High (identity), unit unknown |
| 9–10 | u16 ×0.001 g | 0–5,171 | Soot-load estimate | Drops to 0 in both regenerations; falls on long fast drives without regen (e.g. 3,532 → 718); rises 13–65 counts/km in town. Grams at 0.001 is the best-supported unit (see "Soot unit" below). | FAPsoot ×0.001 | Probable (identity), **unit Inferred** (retained, O-1) |
| 11 | u8 | 91–93 | Ash ("cendres") index | Never decreases; +2 over 2,350 km | FAPcinder | Probable |
| 12–14 | u24, km | 13,184–15,616 | Remaining DPF distance estimate | Fell 2,432 km while the counter rose 2,352 km (ratio 1.03), but only in steps of −120/−240/−320 (15) and +8 (21); per-capture ratio swings 0–2. A periodically recomputed estimate, not a countdown. | FAPlifeLeft | Probable |
| 15–16 | u16, mbar | 0–249 | DPF differential pressure | r = 0.97 with an exhaust volumetric-flow proxy (air × rpm × T) | FAPDiffPressure | High |
| 17–18 | u16 | 940 constant | Additive reference quantity | Remain + dosed = 940 in every poll | FAPAdditiveVol | Probable |
| 19–20 | u16, mL (app convention) | 150–161 | Additive remaining (ECU estimate) | = 940 − bytes 21–22 exactly; falls ~4.7 per 1,000 km. Forum sources agree the level is estimated from dosing, not measured. | FAPAdditiveRemain | High (identity); unit per FAP app |
| 21–22 | u16 | 779–790 | **Cumulative additive dosed** | Rises by exactly what remaining loses | FAPdeposits (no unit) | **Probable** |
| 23–24 | u16, °C | 38–638 | DPF temperature (alternate) | Rank correlation 1.00 with 25–26; p99 \|Δ\| ≤ 1 °C. Redundant. | FAPTempAlt | High (identity) |
| 25–26 | u16, °C | 38–639 | DPF temperature | Median 572 °C in regeneration, ~370 °C otherwise | FAPtemp | High |
| 27 | u8 | 0x00 / 0x10 / 0x1C | Regen status: 0x00 engine off, 0x10 running, 0x1C active regeneration (bits 2+3) | 587 polls in two events, both followed by the counter reset | RegenStatus | Confirmed |
| 27 bits 5–6 | mask 0x60 | always 0 | Never set in the data | — | PowerConsumersRegenAuth | Unknown (no evidence) |
| 28–29 | u16, km | 0–1,000 | Km since last regeneration | Per-capture deltas equal integrated speed (117 km in 117.3 km); resets to 0 as each regeneration ends | LastRegen | Confirmed |
| 30–31 | u16, km | 1001 constant | Regeneration interval, or the average of recent intervals (indistinguishable here) | Unchanged across two recorded regenerations, which both began ~0.6 km after bytes 28–29 reached 1000. Odometer minus bytes 28–29 implies regenerations at 159,479 / 160,482 / 161,480 / 162,482 km: one every ~1,000 km. An average of such intervals would also read ≈1001. | Avg10regen ("average of last 10") | Probable (≈ interval); "average" neither confirmed nor refuted |
| 32 | u8, % | 0–100 | Unknown regen-related ratio: 100 most of the time, drops during one regeneration and at session start | ρ = 0.73 with speed | ShortTermRegenCapacity | Candidate |
| 33 | u8 | 78–84 | Slow-moving index | Changes between journeys only | LongTermRegenCapacity | Candidate |
| 34–36 | u24, km | 160,344–162,696 | Distance counter, 8 km steps; value consistent with the vehicle odometer | Matches integrated speed to 1.1 %; the owner's 169,000–172,200 km on 26 Nov 2026 needs ≥ 43–66 km/day since the last capture; not miles, not a replacement-DPF count. DPF life left + counter = 175,900 km in every capture | FAPdistance | **Confirmed** (unit); odometer **probable** (V3) |

## 21CC8001 — pedals / gear / electrical / status

| +Off | Type / scale | Range | Interpretation | Evidence and contradictions | Existing | Confidence |
|---|---|---|---|---|---|---|
| 3 bit 0 | bit | — | Clutch switch | 1.000 when clutch pedal > 50 %, 0.000 at 0 % | CL | Confirmed |
| 3 bits 1, 2 | mask 0x06 | — | Brake switches (two contacts, always equal) | Never set with throttle open (0.000); set in 60 % of polls decelerating > 1.5 km/h/s | BR | High |
| 3 bit 4 | bit | — | Permit-style flag: set in 94–99 % of gear 4–6 polls, never in 1–3, N or R, never with the brake, minimum speed 34–42 km/h. Looks like a cruise-control or limiter permit. | — | — | Candidate (new, not exposed) |
| 3 bits 5, 7 | bit | — | Almost always 1 | — | — | Unknown |
| 4–5 / 6–7 | u16, mV | 256–3,839 / 0–2,047 | Pedal track 1 / track 2 (half) | Redundant pedal sensor pattern | PedalSensorV1/V2 | High |
| 8 | u8, % | 0–100 | Accelerator pedal | Canonical pedal | AccelPedalPos | Confirmed |
| 9 | enum | 0–6, 9 | Gear (0 = N, 9 = R) | Ratios 8.5 / 16.3 / 26.8 / 37.9 / 47.4 / 57.7 km/h per 1000 rpm, IQR ±1 % | Gear | Confirmed |
| 10 | — | 0 | Unused | — | — | Unknown (constant) |
| 11 | u8 | 29–254 | Unknown; changes rarely; ρ ≈ 0.6 with DPF temperature, speed and rpm | — | — | Candidate |
| 12–14, 24, 26 | — | 0xFF | Unused | Constant | (13 = AlternatorProgressiveChargeRef) | **Unknown**: byte 13 is 0xFF in every response |
| 15 | u8 ×0.1, V | 11.6–14.9 | Battery voltage | 12.2 V engine off, 14.5 V running | Battery | High |
| 16–21 | 3×u16 ×0.001 | 5.000 constant | **Not live measurements**: exactly 5000 in all 127,599 responses | A real supply reading would jitter by mV | Supply5V_1 (confirmed), _2/_3 (candidate) | **Rejected** as live supply measurement → Unknown |
| 22 | u8 ×0.25, °C | 17–31 | A slow temperature that is **not ambient**: on 90-minute trips with steady 16–18 °C outside air it climbs from 17–18 to 22–23 °C and stays; 1 °C steps; tracks fuel temperature (r = 0.89) | An early WP2 draft called it "lagged ambient"; the review refuted that | FilteredAmbientTemp_C (provisional) | **Candidate** (identity unknown) |
| 23 bit 1 | bit | — | Oil-pressure warning: set only with the engine stopped | 1.000 at rpm 0 (n = 2,654); 0 running | OIL | High |
| 25 | u8, % | 0–100 | Clutch pedal position | Drives bit 0 | ClutchPedalPosition_pct | Confirmed |
| 27 | u8 | 1 / 5 / 9 / 13 | Cooling thermal state (bits 2, 3) | Weak relation to coolant temperature | CoolingThermalStateRaw | Unknown meaning (existing) |
| 28 | u8 | 3 constant | — | — | — | Unknown (constant) |

## 21CD8001 — coolant / A/C / oil

| +Off | Type / scale | Range | Interpretation | Evidence and contradictions | Existing | Confidence |
|---|---|---|---|---|---|---|
| 3 | u8, −50 °C | 18–98 | Coolant temperature | Cold-start agreement; warm ~83 °C | Coolant | High |
| 4 | u8 | 0–75 | Fan demand | Non-zero values only with fan active | CoolingFanDemandRaw | Probable |
| 5 / 7 | u8 / bool | 0x00, 0x29 / 0, 1 | Fan status / fan active (always change together, n = 4,164) | — | CoolingFan* | High |
| 6 | — | 0xFF | Unused | — | — | Unknown (constant) |
| 8, 9 | — | 0x00 | Unused | — | — | Unknown (constant) |
| 10 | u8 ×0.1, bar | 3.3–8.7 | A/C refrigerant pressure | ρ = 0.84 with ambient temperature, as static refrigerant pressure should be. It reads ~2.8 bar below R134a/R1234yf saturation at ambient (sd 1.0): either a gauge/offset convention or a low refrigerant charge. | AirCPress | Probable (identity); offset needs a gauge check |
| 11 | u8 | 0 / 1 | Oil-pressure switch: 1 only with the engine stopped | Agrees with 21CC8001 +23 bit 1 | OilPressureSwitch | High |
| 12 | u8 | 0xCD constant | — | — | — | Unknown (constant) |
| 13–14 | u16 | 0x02FA constant | Possibly a key-on oil-level reading (would be static) | Constant in every response | OilLevelSensorV | Candidate (unresolved) |

## Unit status (owner decision O-1, 2026-11-25)

Physically plausible inferred units are kept and displayed. Inferring units
from physical behaviour was an intentional part of the original
reverse-engineering. Each unit is classified as follows. **Confirmed:** an
independent physical check pins it. **Inferred:** supported by behaviour,
operating range and relationships, and not contradicted. **Unknown:** no
supported unit.

| Field | Unit shown | Status | Basis |
|---|---|---|---|
| Engine speed | rpm | Confirmed | Gear-ratio clusters |
| Vehicle speed | km/h (shown as mph) | Confirmed | Integral vs distance counter, 8.053 ± 0.018 km per 8 counts |
| Distance counter, km since regen, DPF life left | km (shown as mi) | Confirmed (counters); life left is a stepped estimate | Increments match integrated speed |
| Injected fuel quantity | mg/stroke | Inferred, strongly supported | Lambda closure (median 1.007), and journey consumption 5.2–6.0 L/100 km |
| Air mass target/measured | mg/stroke | Inferred, strongly supported | Lambda closure |
| Lambda | dimensionless | Inferred, strongly supported | Closure with air and fuel; the ratio depends on the assumed stoichiometric value (1.00 at 14.3, 1.03 at 14.7) |
| Rail pressure | bar | Inferred | Idle ~330 bar, 1,575 bar maximum, tight target tracking |
| Boost / atmospheric pressure | mbar absolute | Confirmed (boost) / Inferred (atmospheric) | Engine off reads atmospheric −3 mbar; 1,000–1,030 mbar |
| DPF differential pressure | mbar | Inferred | r = 0.97 with exhaust volumetric flow |
| Temperatures (−50 offset) | °C | Confirmed | Converge at 24 cold starts |
| DPF temperatures | °C | Inferred | ~370 °C normal, 570–640 °C in regeneration |
| Battery | V | Inferred | 12.2 V engine off, 14.5 V running |
| A/C pressure | bar | Inferred; offset unresolved | Follows ambient temperature; ~2.8 bar below saturation (V2) |
| Injection duration | ms | Inferred | Scales with quantity and inversely with rail pressure |
| **DPF soot** | **g** (×0.001) | **Inferred; retained** | See analysis below |
| Additive remaining / dosed | mL | Inferred (FAP-app convention) | ~4.7 per 1,000 km, matching an owner's published FAP-app figures |
| Ash index, regen ratio bytes, CC +11 | — | Unknown | No supported unit |
| Fuel rate and journey fuel (derived) | L/h, L | Inferred | Injected quantity × rpm × 4 cylinders at an assumed 0.835 kg/L diesel density (EN 590: 0.82–0.845, ±1.5 %). No ECU field reports fuel rate, fuel total or economy (all 209 byte/word fields tested; `wp2-ecu-findings.md` §5d) |

### Soot unit: competing interpretations

On journeys where soot builds up (short and urban trips, average 26–67 km/h,
no regeneration), the soot word rises **13–65 counts per km** in 18 of 19
journeys (median 27; one journey 1.8). Long motorway runs net ≈ 0 or negative (passive burn at
370–420 °C).

| Interpretation | Implied soot accumulation | Assessment |
|---|---|---|
| **g ×0.001 (current)** | 13–65 mg/km | Consistent with typical engine-out particulate for a common-rail diesel of this era (tens of mg/km). **Retained.** |
| g ×0.01 | 130–650 mg/km | An order of magnitude too high for a healthy engine (visible smoke). Rejected. |
| g/L ×0.001 (concentration) | ×DPF volume (~2.5 L assumed): 33–160 mg/km | The upper end is implausible; no evidence the ECU reports a concentration. Not adopted. |
| % of capacity | — | Cannot be tested; one forum report uses % for a related display. Unresolved alternative. |

At the two recorded regenerations the soot word read 2,288 and 5,171
(2.3 / 5.2 g). Regeneration here is distance-scheduled (1,000 km) with
Eolys-assisted burn, so a low soot mass at the trigger is plausible.

## Validation still needed (hardware or external)

| ID | Item | Method |
|---|---|---|
| V1 | Soot scale (g or %) | Read the same moment with Diagbox, or the FAP app, alongside FoxDash |
| V2 | A/C pressure offset | Gauge on the high-side port, engine off, next to the FoxDash reading |
| V3 | Distance counter: odometer (probable) or km since an original DPF | Note the cluster odometer and logged `fapDistance_mi` at the same moment; odometer if within ~5 mi |
| V4 | Regeneration interval 1001 km | Observe a third regeneration start at LastRegen = 1000 |
| V5 | Additive units and 940 reference | After an Eolys top-up and counter reset, record the new values |
| V6 | 21CC8001 +11 and 21CB8001 +32/+33 | Log through a forced regeneration (Diagbox) and a cold soak |
