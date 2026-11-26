# Hardware validation required before release

Everything in this review was validated offline against recorded journeys,
replays, mocks and simulated hardware. The checks below need the Raspberry
Pi Zero 2 W, the vLinker adapter and the car. Nothing has been deployed.

Deploy one build containing all review commits (see `PROGRAMME.md`). Keep the
current `bdae72c` release tarball (`release/FoxDash-Pi-2026-11-25-bdae72c.tar.gz`)
as the rollback.

| ID | What | How | Pass criterion |
|---|---|---|---|
| H1 | Pi CPU after WP1 | Car off, then a 15-min drive. `top -H -p $(pgrep -f foxdash_lite)` sampled every 5 s, recording per-thread CPU (main/UI, foxdash-runtime, foxdash-led). Compare with the recorded baseline (main 18 % car-off; replay 65 %). | No thread higher than baseline; UI thread lower while driving. |
| H2 | ECU poll rate (O1) | After a drive, compute the median poll cycle from `psa_raw_blocks_*` with `tools/bench`-style grouping (first-response to first-response). | Median cycle ≤ the recorded 0.74–0.79 s. Record the value. |
| H3 | Silent-ECU recovery (R4) | Engine running, then ignition off for ~20 s (less than the 60 s shutdown countdown), then restart. Watch the session text log for "ECU silent … re-initialising adapter" and confirm telemetry returns. Repeat with ignition off for ~5 s. | Telemetry resumes within ~30 s of the ECU being back, without restarting FoxDash. |
| H4 | Logging-failure isolation (R1) | On a spare SD card or a loop-mounted small filesystem as `--log-dir`, fill the filesystem while driving or replaying live. | Dashboard keeps updating; session note "Log stream … write failed"; no reconnect loop. |
| H5 | LEDs unchanged (P2) | Visual check of the BlinkStick against the dashboard for efficiency colour, mood width, guidance marker and regen amber. | Same behaviour as before; no flicker. |
| H6 | (Optional) blocking serial reads (M3) | Only if M3 is taken up: compare response_time_ms distributions before and after. | No timeouts; response time not worse. |
| H7 | Archive at boot (P4) | Boot with a completed journey left loose in `~/CarOBD/logs`. Check the `journey_cleanup` line in the next session text and that the zip verifies. | Archive created and sources removed; no failures. |
| H8 | WP2 changes | See `wp2-ecu-findings.md` and catalogue V1–V6. | As listed there. |
| H9 | Dashboard readability on the HyperPixel (800×480) | Check every card at day and night brightness: the new Lambda row, the restored Driver acceleration range, "~" estimates, the countdown banner. Compare with `docs/review/screens/after/`. | All text readable; no clipping; layout matches the screenshots. |
| H10 | Lambda warm-up | Cold start: note how long Lambda shows "warm-up", then that it reads ~3–5 at warm idle and drops under load. | "warm-up" for a few seconds up to ~2.5 min; readings settle within ~5 min of a cold start; "fuel cut" on overrun. |
| H11 | Fuel use | Brim-to-brim fill-up over a few journeys; compare litres added with the sum of `journey_fuel_l` in each session's notes (or the last `journeyFuel_l` in each UI log). Optionally compare `journeyDistance_km` → L/100 km with the cluster's trip mpg. | Within ~5 % (density and injector-model uncertainty). Record the ratio. |
| H12 | D1 log durability | Normal ignition-off shutdown, then confirm the journey zip contains complete final rows. Optional, with the UPS disconnected on a bench: cut power mid-replay and confirm no more than ~5–10 s of rows is missing. | Graceful: nothing lost. Hard cut: loss ≤ ~10 s. |
| H13 | D3 and D2 visual check | Watch bars during acceleration and lift-off; confirm the pulses and heartbeat look as before. | No visible jumps; pulses unchanged. |
| H14 | Fuel-cut cue | On a long downhill in gear with the foot off: the cue reads "Good lift…" and the LED marker centres, rather than "Shift up". | As described. |
