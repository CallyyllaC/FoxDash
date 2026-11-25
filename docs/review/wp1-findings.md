# WP1 findings register — engineering review and optimisation

Review date 2026-11-25, baseline `bdae72c`. Severity: **High** means a plausible
scenario loses dashboard function or silently corrupts data. **Medium** means
incorrect behaviour or data loss in a narrower scenario, or a material
resource cost. **Low** means a minor defect, maintainability or a small cost.

Desktop measurements (AMD Ryzen 32-thread, Python 3.14.2, Windows 11) show
relative effect on identical inputs only. They are **not** Raspberry Pi
Zero 2 W measurements. The Pi-side checks are listed in
`hardware-validation.md`.

Evidence data: 73 raw ELM captures, 2026-06-17 … 2026-07-04, 128,061 polls,
724,084 command responses, about 27 hours of recorded engine time.
Benchmarks use `psa_raw_blocks_20260703_193859.csv` (a 96-minute journey).

Status: Implemented & validated · Deferred (justified) · Rejected · Owner decision.

## Summary

| ID | Component | Finding | Sev | Status | Commit |
|---|---|---|---|---|---|
| R1 | runtime, obd_reader | Any exception in logging or scoring during a poll was treated as a serial fault, so the adapter was closed and re-initialised. A full SD card left the dashboard permanently "reconnecting". | High | Validated | `b9f7566` |
| R2 | psa_protocol (ISO-TP) | Reassembly ignored consecutive-frame sequence numbers and the declared length. A lost, repeated or truncated frame decoded as a valid, shifted body. | Medium | Validated | `6becfd9` |
| R3 | telemetry_logger | The unknown-byte timeseries header was frozen from the first decoded poll. Commands absent from that poll were silently dropped all journey. | Medium | Validated | `b9f7566`, `2cd88da` |
| R4 | obd_reader | No recovery when the adapter stays open but the ECU stops answering. Setup only re-ran after a serial exception. | Medium | Implemented; needs car | `9c711d2` |
| R5 | conversion | `convert-log` re-scored with the pass-1 engine, not the calibrated engine the dashboard uses. | Medium | Validated | `c191174` |
| R6 | runtime, source_adapters | Replay derived acceleration, DPF trend and mood dwell from wall-clock time, so replay speed scaled them. The website export runs at 2×. | Low | Validated | `c191174` |
| R7 | telemetry_engine | The pedal fallback looked up `DriverDemandMirror_C9/CA`, names that never occur in canonical rows. Dead code. | Low | Validated | `c191174` |
| R8 | telemetry_logger | Writer lookups happened outside the lock, so a write racing `close()` raised `KeyError` on a worker thread. A late poll could also re-open a closed file. | Low | Validated | `b9f7566` |
| P1 | telemetry_logger, log_format | Logging was ~2/3 of per-poll reader-thread time: one flush syscall per row (~39 per poll), per-value decimal-place string logic, deep-copying `asdict`. | Medium | Validated | `56fe3db` |
| P2 | led_app | The 50 Hz LED worker re-rendered and re-eased 96 channels every tick, although inputs change 1–3 times a second. | Medium | Validated | `3c12eff` |
| P3 | app | Alert cards re-assigned unchanged styles each pulse tick, and the static dither texture was re-rasterised on every repaint. | Medium | Validated | `8933bd0` |
| P4 | log_archive | Each archive was decompressed four times at boot and compressed at level 9. | Low | Validated | `eebd8f8` |
| P5 | telemetry_engine | Pass-1 economy and mood scores are computed, then discarded by the calibrated engine. | Low | Rejected (no meaningful gain) | — |
| M1 | telemetry_engine, telemetry_calibration | Two divergent scoring implementations exist. Only pass 2 is user-visible. | Low | Deferred | — |
| M2 | psa_protocol | The decoded CSV carries duplicated legacy alias columns (the same bytes under two names). | Low | Deferred | — |
| M3 | obd_reader | Serial reads busy-poll `in_waiting` every 3 ms, waking up against the UI thread's GIL. | Low | Deferred (needs hardware) | — |
| D1 | telemetry_logger | fsync every 25 rows per stream meant ~1.3 fsync per poll on the reader thread. | — | **Approved → Validated**: 5 s background syncer | `ad86bfd` |
| D2 | app | Pulsing colours (OBD heartbeat, alert borders) cost ~35 % of UI-thread time. | — | **Retained** by owner (intentional character) | — |
| D3 | app | Bar easing at 10 Hz costs ~25 % of UI-thread time. | — | **Conditionally approved → Validated**: cell snap + settled-card skip | `cd62722` |
| O1 | system | The recorded poll cycle is 0.74–0.79 s (≈1.3 Hz) against a 250 ms configured interval. About 0.3 s per cycle is spent outside the bus. | Observation | Hardware check | — |
| O2 | app thresholds | The flow-card alert (air-mass error > 20) is active 58 % of a recorded drive. | Observation | Resolved in WP2 | `959ba4a` |

The following were reviewed with no defects found: `state_store`,
`session_identity`, `power_manager` (state machine, GPIO error handling,
shutdown sequence), `backlight`, `linked_brightness`, `brightness_policy`,
`i2c_controller`, `blinkstick_rgbw`, `regime_model` (observation-only and not
used at runtime), launch and kiosk scripts.

---

## R1 — Logging or scoring failure looked like an adapter fault (High)

**Where:** `runtime.py` `_on_live_poll`, `_publish`, `_publish_environment`;
`obd_reader.py` `run_forever`.

**Defect:** `PsaObdReader.run_forever` wraps `_poll_once()` and the
`on_poll` callback in one `try`. Any exception logs "reader poll error",
closes the serial port, sleeps 2 s and runs the full ELM setup again. The
runtime's `on_poll` performs CSV logging, engine scoring and publishing. With
a full SD card, every poll raised `OSError(ENOSPC)` from the logger, so the
dashboard cycled through reconnects and never showed telemetry. The same
applied to a scoring bug triggered by unusual data. The I²C worker treated
an ambient-log failure as a sensor fault, closing the bus and reporting the
sensor in error.

**Evidence:** `tests/test_runtime_resilience.py`. On `bdae72c`,
`_on_live_poll` raises `OSError: [Errno 28]` (5 errors, 1 failure across the
new tests).

**Resolution:** Logging calls run through `_log_safely`, which keeps a
rate-limited note in the session log. An engine exception is published as an
`error` status instead of propagating. In the logger, one failing stream no
longer prevents the other streams of the same poll from being written, and
failures are counted in `write_errors`.

**Validation:** 7 new tests, full suite green.

**Remaining limitation:** With a full card the session record is lost (by
nature), but the dashboard and LEDs keep working.

## R2 — ISO-TP reassembly accepted inconsistent responses (Medium)

**Where:** `psa_protocol.reassemble_isotp_raw_header`.

**Defect:** Consecutive frames were appended without checking their sequence
numbers. A first frame's declared length was only used to truncate. If a CAN
frame was lost (ELM buffer overflow, bus error), every later byte shifted by
7 and the body still parsed as `ok`. For 21CB8001 that moves DPF pressure,
additive and regen counters onto the wrong bytes.

**Evidence:** A real recorded 21CB8001 response with frame SN=2 removed. The
old code returns `ok` with a 30-byte body. Five targeted tests fail on
`bdae72c` (`tests/test_isotp_integrity.py`).

**Resolution:** A response is accepted only as exactly one single frame, or
a first frame followed by consecutive frames numbered 1, 2, … (mod 16) that
carry at least the declared length. Partial bytes are kept in `payload_hex`
for the raw log.

**Validation:** All **724,084** recorded responses re-parse to byte-identical
bodies and statuses. No recorded response is lost (643,548 ok; 80,536
"no hex frames", all `CAN ERROR` while the bus was asleep).

**Remaining limitation:** No recorded instance of frame loss exists, so the
protection is defensive.

## R3 — Unknown-byte header frozen from the first poll (Medium)

**Where:** `telemetry_logger.log_poll_result`.

**Defect:** The `psa_unknown_timeseries` header was taken from the first
poll that decoded anything. If any command failed on that poll, its unknown
bytes were dropped by `extrasaction="ignore"` for the rest of the journey.
This is exactly the data WP2 relies on.

**Resolution:** Rows are buffered (bounded at 200) until a poll in which
every polled command answered, and that poll defines the header. A journey
that ends first is written with the union of the columns seen. Any later
column outside the header is noted once.

**Validation:** Two new tests. Normal journeys produce byte-identical files
(see P1 equivalence).

**Follow-up from the final code review (`2cd88da`).** The first version of
the deferred header had three weaknesses, now fixed and tested:

- a failed open lost the stream for the journey;
- close() racing a late reader could open the file twice;
- buffered rows waited up to 200 polls in RAM.

The open now happens before the header is set, failures are counted and
retried, the decide-and-open step runs under the logger lock, and the wait
is also capped at 30 s.

## R4 — No recovery from a silent ECU (Medium; needs car)

**Where:** `obd_reader.run_forever`.

**Defect:** ELM and profile setup (`ATZ … ATSH6A8 ATCRA688 … 81`) only re-ran
after a serial exception. When the adapter stayed open but no command
answered, polling continued unchanged forever. The recorded June 19
sessions show this state persisting for up to 695 consecutive polls
(`CAN ERROR`, bus asleep). Whether the SID807 needs the setup again after a
restart (for example a stall followed by an ignition cycle shorter than the
60 s shutdown countdown) cannot be determined from the data.

**Resolution:** After `silent_polls_before_reinit` (30) consecutive polls
with no answering command, the reader reports
"ECU silent … re-initialising adapter", closes the adapter and takes the
normal reconnect path. Setting it to 0 disables the behaviour.

**Validation:** 3 tests with a scripted ELM (silent → re-init → recovered;
a partially answering ECU is left alone; the watchdog can be disabled).

**Hardware validation:** See `hardware-validation.md` H3.

## R5 — `convert-log` used the wrong engine (Medium)

`conversion.load_snapshots_from_csv` instantiated `TelemetryEngine`, whose
economy, mood and guidance outputs are intermediate values. The live runtime
uses `CalibratedTelemetryEngine`, so converted CSVs disagreed with what the
driver saw. Fixed, with a test that compares against the calibrated engine.

## R6 — Replay time base (Low)

`ReplaySource` frames carried no source time, so the engine used
`time.monotonic()`. At `--replay-speed 2` every derivative doubled. Frames now
carry the log's own clock, and a wrap-around or backwards timestamp advances
it by 5 s, past the engine's 4 s acceleration-reset gap. A test shows a 1 m/s²
ramp reads 1.000 at replay speed 1000×.

## R7 — Dead pedal fallback (Low)

`build_proxy_values` read `DriverDemandMirror_C9/CA`, but canonical rows name
them `driverDemandMirrorC9/CA`. The fallback is corrected and tested. Its
practical reach is small: when 21CC8001 fails, RPM and speed are also
missing (see WP2 on cross-block redundancy).

## R8 — Close race (Low)

Writers are now looked up under the lock. A closed logger ignores late
writes and never re-opens files.

## P1 — Logging cost on the reader thread (Medium)

| Metric (1,500 polls, median of 3 interleaved runs) | `bdae72c` | now | Δ |
|---|---|---|---|
| Logging per poll (µs) | 1,595 | 1,053 | −34 % |
| Publish + UI row per poll (µs) | 211 | 153 | −28 % |
| Write syscalls per poll | ~39 | ~5 | −87 % |
| fsync per poll | 1.57 | 1.29 | −18 % |

The fsync rule still applies: a stream is fsynced each time it passes another
25 rows. Batching merges multiple crossings within one poll.

**Equivalence:** A deterministic 3,000-poll journey written by `bdae72c` and
by the new code gives byte-identical raw, connection, decoded, change,
unknown, UI, ambient, final-values, unknown-report and schema files. Only the
session text differs, by wall-clock time and directory.

**Durability trade-off:** Rows now reach the OS at the end of each logged
event rather than each row. A process crash mid-poll can lose that poll's
rows (≤ 1 poll). Power-loss durability is governed by fsync and is
unchanged.

## P2 — LED worker (Medium)

The mapper output is cached by the identity of the immutable published
state. Easing uses identical arithmetic inline. Frames and brightness are
bit-identical over 22,200 ticks with varying ambient light.
**75 → 22 µs per tick (−70 %)**, about 2.6 ms of CPU per second saved on the
desktop at 50 Hz.

## P3 — Dashboard repaint work (Medium)

While a card alert pulses, the border and title colours change every tick.
Previously four style attributes were re-assigned, each forcing a refresh,
and the 48×8 dither texture was re-converted to strips on every repaint. Now:

- only the attributes that changed are assigned (cards and DPF strip);
- palette colours are cached per brightness level;
- `DitherCard.render_line` serves strips cached per size, colour and visual
  style.

| Per 10 Hz tick (300 polls, 2,100 ticks, median of 3 interleaved) | `bdae72c` | now | Δ |
|---|---|---|---|
| UI thread total (ms) | 6.77 | 6.06 | −10.5 % |
| `refresh_dashboard` (ms) | 2.15 | 1.90 | −11.5 % |
| Compositor (ms) | 4.62 | 4.16 | −10.0 % |
| Text→strip conversions | 3.44 | 2.77 | −19.5 % |

**Equivalence:** SHA-256 of every exported frame is identical to `bdae72c`
across 2,100 recorded ticks (normal and debug views) and 480 synthetic ticks
with brightness changes and alert pulses.

## P4 — Archiving (Low)

`testzip()` repeated the CRC check that reading every entry to its end
already performs. It is removed, and a test proves a corrupted entry still
fails verification. Compression level 9 → 6: on the 55 MB journey, half the
CPU for a 1.6 % larger archive. **1.28 s → 0.69 s CPU** per journey (desktop).

## P5 — Duplicate pass-1 scoring (Rejected)

Measured at **19 µs per poll** out of 181 µs for the engine. At the recorded
~1.3 polls/s that is ~25 µs of CPU per second on the desktop: no meaningful
benefit. The refactor risk (pass-1 values remain in the snapshot when
telemetry is invalid) outweighs it.

## M1–M3 — Deferred

- **M1:** Consolidating the two scoring layers changes a public data path
  and its tests for no user-visible gain. Recommended as part of any future
  scoring revision.
- **M2:** Removing alias columns changes the decoded-CSV schema used by
  historical tooling. Do it only with a schema-version bump.
- **M3:** Replacing the 3 ms `in_waiting` poll with blocking reads would cut
  wake-ups. It changes serial timing and cannot be validated without the
  adapter (`hardware-validation.md` H6).

## Owner decisions (ruled 2026-11-25)

### D1: time-based fsync (approved, implemented `ad86bfd`)

Every logged event still hands its rows to the OS when it ends. A
`foxdash-log-sync` thread fsyncs every stream written since its previous
pass every 5 s. File descriptors are collected under the write lock and
fsynced outside it, so writers never wait for the SD card. `close()` (normal
exit and the ignition shutdown sequence) forces a sync of every stream, the
final-values and unknown-report files and the log directory. fsync failures
are counted, never raised, so ECU communication and live telemetry are
unaffected.

| 1,500 recorded polls, median of 3 interleaved runs | Before | After |
|---|---|---|
| Reader-thread logging per poll (µs) | 1,045 | **483** (−54 %) |
| p95 (µs) | 1,555 | **570** |
| fsync on the reader thread per poll | 1.29 | **0** |
| fsyncs per minute of journey (estimate) | ~100 | ~70, off the reader thread |

**Data-loss window.** An unexpected power loss (the UPS failing) can lose
up to ~5 s of rows, plus whatever the filesystem has not yet committed (ext4
commits metadata every 5 s by default). A graceful shutdown loses nothing.
Formats and content are unchanged.

### D2: pulses (retained)

No change. The colour pulses, frequencies and heartbeat stay as designed.
Only output-identical optimisations were made (P3, D3's card skip).

### D3: bar snapping (conditionally approved, implemented `cd62722`)

Bars here are drawn in whole cells, so "within one drawn sub-cell" means the
eased bar already draws the target's cells. At that point the glide is
finished. A card whose bars have all settled is not rebuilt until its
snapshot or trend arrows change.

| 2,100 recorded ticks vs previous build | Before | After |
|---|---|---|
| `refresh_dashboard` (ms/tick) | 1.60 | **1.03** (−36 %) |
| UI thread total (ms/tick) | 4.86 | **4.34** (−10.6 %) |
| Repaints (strip conversions/tick) | 2.648 | 2.647 |
| Frames differing | — | 143 (6.8 %), each by **exactly one cell on ≤ 3 bars for ≤ 0.3 s**, mid-glide |

The conditions are met: the checks cost less than the work they remove;
there is a measurable net gain; the result is indistinguishable in practice;
and bars never arrive later than before. `FoxDashApp.BAR_CELL_SNAP`
switches it off for comparison.

### D4: persistence (rejected); flow-threshold correction documented

No persistence, smoothing, hysteresis or suppression was added. Boost, rail
and air deviation colours and card alerts react on the tick the deviation
appears and clear on the next tick (test `ImmediateDeviationFeedbackTests`).
The flow-card threshold correction is documented in
`wp2-ecu-findings.md` §5a.

## Observations

- **O1:** Over 128k recorded polls the median poll cycle was 0.74–0.79 s,
  with five command responses of ~90 ms each (~0.45 s). About 0.3 s per cycle
  was spent outside the bus by the July build: logging, fsync, scoring and
  GIL contention with a UI thread measured at 65 % of a core. The 250 ms
  `poll_interval_ms` is never reached. The P1 changes and D1/D2 act directly
  on this gap. Measure on the Pi (H2).
- **O2:** Passed to WP2 (automotive thresholds).
