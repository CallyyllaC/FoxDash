# Raspberry Pi deployment and hardware validation plan

Nothing from this review has been deployed. The Pi still runs the
`bdae72c` release (`release/FoxDash-Pi-2026-11-25-bdae72c.tar.gz`), which is
also the rollback image. This plan is for the owner to carry out.

## 1. What changes on the Pi

| Area | Change | Visible effect |
|---|---|---|
| Reliability | Logging failures isolated from the reader (R1); strict ISO-TP (R2); silent-ECU re-initialisation after 30 polls (R4) | None in normal running; a log note when they trigger |
| Performance | Batched log flushing (P1); LED target cache (P2); alert-card restyling (P3); archive level 6 and single verification (P4) | Lower CPU; identical logs, LEDs and frames |
| ECU | Lambda exposed; regen interval, additive dosed, constants relabelled; RPM/speed fallback (WP2) | Debug card: "interval" and a Lambda line; new log columns |
| Feedback | Flow-card air-mass alert uses max(55 mg, 11 % of target) | Flow card alerts about half as often |

| Owner decisions | D1 5 s background fsync; D3 bar snap + settled-card skip; D2 pulses and D4 immediate feedback unchanged by design | Lower reader/UI CPU; visuals effectively identical |
| ECU-driven dashboard | Lambda replaces AirMix; Driver card unchanged (acceleration range kept); fuel use in L/h in debug and logs; "~" on Eolys and DPF life; fuel-cut cue | See `docs/review/screens/after/` |

Configuration, launchers, kiosk session, boot theme, power management and
the backlight/sudo rules are **unchanged**, so no setup script needs to be
re-run.

## 2. Pre-deployment (on the PC)

1. `python -m unittest discover -s tests`. Expect all tests to pass.
2. Build the release tarball the same way as the 2026-11-25 release, from
   the reviewed commit, and record its SHA-256 next to the tarball.
3. Keep the `bdae72c` tarball for rollback.

## 3. Deployment (owner, on the Pi)

1. Car off, Pi on mains or USB power (not running on the UPS countdown).
2. Stop FoxDash: `pkill -f run_dashboard_visible.sh` (the kiosk relaunches
   on the next login, so do this from SSH).
3. Back up the current install directory, for example
   `cp -a ~/foxdash_lite_textual ~/foxdash_lite_textual.bdae72c`.
4. Unpack the new tarball over the install directory. Logs in `~/CarOBD/logs`
   are untouched.
5. Run `scripts/linux/ensure_env.sh` (no new dependencies are expected).
6. Reboot and confirm the boot animation, kiosk and dashboard appear as
   before.

**Rollback:** restore the backup directory (or the `bdae72c` tarball) and
reboot.

## 4. Validation sequence

Run these in order; each has a pass criterion in `hardware-validation.md`.

| Step | Checks | Notes |
|---|---|---|
| A. Car off, ignition on, 10 min | H1 (car-off CPU), H7 (archive at boot) | Leave a completed journey loose in the log folder beforehand |
| B. Short drive, 15 min | H1 (driving CPU), H2 (poll cycle), H5 (LEDs) | Note whether the flow card still flashes often |
| C. Stop and restart | H3 (silent-ECU recovery): ignition off ~5 s, then ~20 s, both inside the 60 s countdown | Watch for "ECU silent … re-initialising adapter" |
| D. Fill test (optional, spare card or loop file) | H4 | Run FoxDash with `--log-dir` on a nearly full small filesystem |
| D2. Readability and new rows | H9, H10, H13, H14 | During steps A–C |
| D3. Fuel use | H11 | Across the next fill-ups |
| E. Over the following weeks | WP2 V1–V6: soot units, A/C gauge, odometer (one side-by-side reading), third regeneration at 1000 km, Eolys top-up, targeted captures | Each settles an open catalogue item |

## 5. Measurement commands (Pi)

```
top -H -b -d 5 -n 120 -p "$(pgrep -f 'foxdash_lite run' | head -1)" > ~/cpu_$(date +%F_%H%M).txt
```

Poll cycle after a drive (standard library only; run it on the PC with the copied captures if the Pi release omits `tools/`):

```
python tools/ecu/poll_timing.py ~/CarOBD/logs/psa_raw_blocks_*.csv
```

The recorded July baseline is a median cycle of 0.77 s with 94.7 ms median
response (`psa_raw_blocks_20260703_193859.csv`).
