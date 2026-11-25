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
| H8 | WP2 changes | See `wp2-ecu-findings.md` (validation list at the end). | As listed there. |
