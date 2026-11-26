"""WP2 regression tests built from real recorded responses (2026-07-03 journey).

Evidence for every expectation is in docs/review/ecu-parameter-catalogue.md.
"""
from __future__ import annotations

import unittest

from foxdash_lite.app import FoxDashApp
from foxdash_lite.psa_protocol import (
    FIELD_MAP,
    Confidence,
    build_canonical,
    clean_response_lines,
    decode_body,
    extract_hex_frames,
    reassemble_isotp_raw_header,
)
from foxdash_lite.telemetry import DISPLAY_FIELD_NAMES, TelemetrySnapshot
from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine

# psa_raw_blocks_20260703_193859.csv, sample 1 (engine idling, stationary).
RAW = {
    "21CB8001": "688102761FF03260000\r6882104100307EA05C5\r688225C003680000503\r68823AC009803140029\r68824002900016B03E9\r688250050027838\r\r>",
    "21CC8001": "688101F61FF032500A0\r68821019A00CD000000\r6882232FFFFFF8F1388\r68823138813884801FF\r6882400FF0103\r\r>",
    "21CD8001": "688101161FF03250049\r688210000FF00000022\r6882200CD02FA\r\r>",
}


def body(command: str) -> bytes:
    parsed = reassemble_isotp_raw_header(extract_hex_frames(clean_response_lines(RAW[command])))
    assert parsed.body is not None, parsed.parse_status
    return parsed.body


def decoded(*commands: str) -> dict:
    return {command: decode_body(command, body(command)) for command in commands}


class RecordedDecodeTests(unittest.TestCase):
    def test_lambda_is_exposed_from_o2mixture(self) -> None:
        cb = decode_body("21CB8001", body("21CB8001"))
        self.assertAlmostEqual(cb["O2mixture"]["value"], 1.040, places=6)  # 0x0410
        self.assertEqual(cb["O2mixture"]["unit"], "lambda")
        row = build_canonical(decoded("21CB8001", "21CC8001", "21CD8001"))
        self.assertAlmostEqual(row["lambda"], 1.040, places=6)

    def test_additive_remaining_plus_dosed_equals_reference(self) -> None:
        cb = decode_body("21CB8001", body("21CB8001"))
        self.assertEqual(cb["FAPAdditiveVol"]["value"], 940)
        self.assertEqual(cb["FAPAdditiveRemain"]["value"] + cb["FAPdeposits"]["value"], 940)

    def test_regeneration_interval_and_counters(self) -> None:
        cb = decode_body("21CB8001", body("21CB8001"))
        self.assertEqual(cb["Avg10regen"]["raw"], 1001)
        self.assertEqual(cb["LastRegen"]["raw"], 363)
        self.assertEqual(cb["FAPdistance"]["raw"], 161848)
        self.assertEqual(cb["FAPdistance"]["raw"] % 8, 0)

    def test_constant_supply_words_are_not_presented_as_measurements(self) -> None:
        cc = decode_body("21CC8001", body("21CC8001"))
        for name in ("Supply5V_1", "Supply5V_2", "Supply5V_3"):
            self.assertEqual(cc[name]["raw"], 5000)
            self.assertEqual(cc[name]["confidence"], Confidence.UNKNOWN)
        self.assertIsNone(cc["AlternatorProgressiveChargeRef"]["value"])  # always 0xFF

    def test_unidentified_fields_do_not_feed_the_dashboard(self) -> None:
        snapshot_fields = set(DISPLAY_FIELD_NAMES)
        for name in ("airMixerElectrovalve", "filteredAmbientTemp_C", "supply5V_1"):
            self.assertNotIn(name, snapshot_fields)


class HeaderFallbackTests(unittest.TestCase):
    def test_rpm_and_speed_fall_back_when_21cc_is_missing(self) -> None:
        row = build_canonical(decoded("21CB8001", "21CD8001"))
        cd = decode_body("21CD8001", body("21CD8001"))
        self.assertEqual(row["rpm"], cd["RPM"]["value"])
        self.assertEqual(row["speed_mph"], cd["Speed"]["value"])
        self.assertIsNone(row["accelPedal"])

    def test_21cc_values_are_preferred(self) -> None:
        row = build_canonical(decoded("21CB8001", "21CC8001", "21CD8001"))
        cc = decode_body("21CC8001", body("21CC8001"))
        self.assertEqual(row["rpm"], cc["RPM"]["value"])


class SnapshotLambdaTests(unittest.TestCase):
    def test_engine_publishes_lambda(self) -> None:
        row = build_canonical(decoded("21CB8001", "21CC8001", "21CD8001"))
        snapshot = CalibratedTelemetryEngine().process(row, source_time_s=0.0)
        self.assertAlmostEqual(snapshot.lambdaValue, 1.040, places=6)
        # Appended after the pre-WP2 columns so older readers keep positions.
        self.assertGreater(DISPLAY_FIELD_NAMES.index("lambdaValue"), DISPLAY_FIELD_NAMES.index("ambientLightState"))


class FlowAlertThresholdTests(unittest.TestCase):
    """O2: the alert uses the Flow-score tolerance max(55 mg, 11 %)."""

    def _alert(self, error: float, target: float, fuel: float | None = 12.0) -> bool:
        return FoxDashApp._air_flow_alert(TelemetrySnapshot(timestamp="", sample=0, airFlowError=error, airFlowSetting=target, injFlow=fuel))

    def test_normal_tracking_error_is_not_an_alert(self) -> None:
        self.assertFalse(self._alert(40.0, 600.0))   # was an alert at > 20 mg
        self.assertFalse(self._alert(-54.0, 300.0))

    def test_large_errors_still_alert(self) -> None:
        self.assertTrue(self._alert(80.0, 600.0))    # allowed 66 mg
        self.assertTrue(self._alert(-120.0, 900.0))  # allowed 99 mg
        self.assertTrue(self._alert(60.0, None))     # missing target: 55 mg floor

    def test_missing_error_is_not_an_alert(self) -> None:
        self.assertFalse(self._alert(None, 600.0))

    def test_fuel_cut_is_not_an_alert(self) -> None:
        # Overrun: the ECU is not regulating air mass to target.
        self.assertFalse(self._alert(300.0, 600.0, fuel=0.0))
        self.assertFalse(self._alert(300.0, 600.0, fuel=None))


class FuelCutGuidanceTests(unittest.TestCase):
    """Score review: no 'shift up' economy cue while the engine burns no fuel."""

    def _guidance(self, fuel):
        from foxdash_lite.telemetry_calibration import derive_guidance

        snapshot = TelemetrySnapshot(timestamp="", sample=0, telemetryValid=True, scoreConfidence=100.0, rpm=3000.0,
                                     speed_mph=50.0, gear="4", drivingState="engine-braking", injFlow=fuel)
        return derive_guidance(snapshot, 0.0)

    def test_fuel_cut_engine_braking_is_neutral(self) -> None:
        self.assertEqual(self._guidance(0.0), (0.0, "fuel_cut_overrun"))

    def test_fuelled_engine_braking_keeps_lower_rpm_guidance(self) -> None:
        correction, reason = self._guidance(4.0)
        self.assertLess(correction, 0.0)
        self.assertEqual(reason, "engine_braking")

    def test_fuel_cut_cue_is_the_good_lift_tip(self) -> None:
        app = FoxDashApp(state_store=__import__("foxdash_lite.state_store", fromlist=["x"]).DashboardStateStore())
        snapshot = TelemetrySnapshot(timestamp="", sample=0, obdConnection="live", telemetryValid=True,
                                     thermalState="normal", drivingState="engine-braking", guidanceReason="fuel_cut_overrun")
        self.assertEqual(app._feedback(snapshot), ("coasting", "good"))


class DashboardEcuDisplayTests(unittest.TestCase):
    """WP2 dashboard review: lambda row, Driver card and fuel use in L/h."""

    @staticmethod
    def _snap(**kw):
        base = dict(timestamp="", sample=0, rpm=1600.0, speed_mph=50.0, lambdaValue=1.46, lambdaReady=True, injFlow=12.0)
        base.update(kw)
        return TelemetrySnapshot(**base)

    def test_lambda_states(self) -> None:
        text, bar = FoxDashApp._lambda_reading(self._snap())
        self.assertEqual((text.plain, bar), ("1.46", 1.46))
        self.assertEqual(FoxDashApp._lambda_reading(self._snap(lambdaValue=8.0, injFlow=0.0))[0].plain, "fuel cut")
        self.assertEqual(FoxDashApp._lambda_reading(self._snap(lambdaValue=8.0, injFlow=3.0))[0].plain, ">8.0")
        self.assertEqual(FoxDashApp._lambda_reading(self._snap(lambdaReady=False, lambdaValue=1.04))[0].plain, "warm-up")
        self.assertEqual(FoxDashApp._lambda_reading(self._snap(rpm=0.0))[0].plain, "--")
        self.assertEqual(FoxDashApp._lambda_reading(self._snap(lambdaValue=None))[0].plain, "--")

    def test_lambda_ready_latches_after_post_start_default(self) -> None:
        from foxdash_lite.telemetry_engine import TelemetryRollingState, update_lambda_ready

        rolling = TelemetryRollingState()
        seq = [(800, 1.04), (800, 1.04), (820, 1.75), (1500, 1.04), (0, 1.75), (800, 1.04)]
        ready = [update_lambda_ready({"rpm": r, "lambda": l}, rolling) for r, l in seq]
        # default -> warm-up; first departure latches; a genuine 1.04 later stays
        # valid; engine stop resets; next start masks the default again.
        self.assertEqual(ready, [False, False, True, True, False, False])

    def test_driver_card_restores_acceleration_row(self) -> None:
        from rich.console import Console
        from rich.text import Text

        app = FoxDashApp.__new__(FoxDashApp)
        app.trends = None
        snap = self._snap(relativeAccelSessionMin_mps2=-3.4, relativeAccelSessionMax_mps2=2.1, gear="4", fuelRate_lph=2.9)
        app._metric_bar = lambda *a, **k: Text("")

        class _Trends:
            @staticmethod
            def arrow(_key):
                return Text("")

        app.trends = _Trends()
        console = Console(width=60, record=True, color_system=None)
        console.print(app.render_driver(snap))
        out = console.export_text()
        self.assertIn("Acceleration", out)
        self.assertIn("-3.4/+2.1", out)
        self.assertNotIn("mpg", out)
        self.assertNotIn("L/h", out)
        self.assertNotIn("Economy", out)

    def test_fuel_rate_lph_regardless_of_speed_and_journey_totals(self) -> None:
        from foxdash_lite.telemetry_engine import TelemetryRollingState, update_fuel_use

        rolling = TelemetryRollingState()
        # 10 mg/stroke at 2000 rpm, 4 cylinders: 0.6667 g/s = 2.874 L/h at 0.835 kg/L.
        moving = {"injFlow": 10.0, "rpm": 2000.0, "speed_mph": 100 * 0.621371}
        out = None
        for i in range(0, 121):
            out = update_fuel_use(moving, rolling, float(i))
        self.assertAlmostEqual(out["fuelRate_lph"], 2.8743, places=3)
        self.assertAlmostEqual(out["fuelRateAvg_lph"], 2.8743, places=3)
        self.assertAlmostEqual(out["journeyFuel_l"], 2.8743 * 120 / 3600, places=4)
        self.assertAlmostEqual(out["journeyDistance_km"], 100 * 120 / 3600, places=3)
        self.assertAlmostEqual(out["journeyRunTime_s"], 120.0)
        self.assertEqual(set(out), {"fuelRate_lph", "fuelRateAvg_lph", "journeyFuel_l", "journeyDistance_km", "journeyRunTime_s"})
        # Same injection stationary: still L/h, never a different unit.
        idle = {"injFlow": 10.0, "rpm": 2000.0, "speed_mph": 0.0}
        self.assertAlmostEqual(update_fuel_use(idle, rolling, 121.0)["fuelRate_lph"], 2.8743, places=3)
        # Fuel cut: 0 L/h, running time still counts toward the average.
        cut = update_fuel_use({"injFlow": 0.0, "rpm": 1800.0, "speed_mph": 50.0}, rolling, 122.0)
        self.assertEqual(cut["fuelRate_lph"], 0.0)
        self.assertAlmostEqual(cut["journeyRunTime_s"], 122.0)
        # Retrospective economy from the logged totals.
        l_per_100km = cut["journeyFuel_l"] / cut["journeyDistance_km"] * 100.0
        self.assertGreater(l_per_100km, 2.5)
        # Gaps longer than 3 s are not integrated.
        before = (rolling.journey_fuel_l, rolling.journey_km, rolling.journey_run_s)
        update_fuel_use(moving, rolling, 200.0)
        self.assertEqual((rolling.journey_fuel_l, rolling.journey_km, rolling.journey_run_s), before)

    def test_no_average_in_first_minute(self) -> None:
        from foxdash_lite.telemetry_engine import TelemetryRollingState, update_fuel_use

        rolling = TelemetryRollingState()
        row = {"injFlow": 10.0, "rpm": 2000.0, "speed_mph": 30.0}
        for i in range(0, 30):
            out = update_fuel_use(row, rolling, float(i))
        self.assertIsNone(out["fuelRateAvg_lph"])

    def test_journey_fuel_note_line(self) -> None:
        from foxdash_lite.telemetry_logger import _journey_fuel_line

        self.assertEqual(_journey_fuel_line(3.4567, 117.21, 5820.4), "journey_fuel_l=3.457 journey_distance_km=117.21 engine_running_s=5820")
        self.assertEqual(_journey_fuel_line(None, None, None), "journey_fuel_l=-- journey_distance_km=-- engine_running_s=--")


class ImmediateDeviationFeedbackTests(unittest.TestCase):
    """D4 (owner decision): deviation feedback is immediate, never persisted."""

    def test_boost_rail_and_air_deviations_light_their_card_on_the_same_tick(self) -> None:
        app = FoxDashApp(state_store=__import__("foxdash_lite.state_store", fromlist=["x"]).DashboardStateStore())
        seen = {}
        app._set_card_style = lambda name, alert: seen.__setitem__(name, alert)  # type: ignore[method-assign]
        lag = TelemetrySnapshot(timestamp="", sample=1, boostErrorProxy=-886.0, railErrorProxy=0.0,
                                airFlowError=-248.0, airFlowSetting=805.0, injFlow=32.3)
        app._apply_card_alert_styles(lag)
        self.assertTrue(seen["pressure_card"])
        self.assertTrue(seen["flow_card"])
        recovered = TelemetrySnapshot(timestamp="", sample=2, boostErrorProxy=40.0, railErrorProxy=0.0,
                                      airFlowError=6.0, airFlowSetting=297.0, injFlow=10.1)
        app._apply_card_alert_styles(recovered)
        self.assertFalse(seen["pressure_card"])
        self.assertFalse(seen["flow_card"])
        rail = TelemetrySnapshot(timestamp="", sample=3, railErrorProxy=-170.0)
        app._apply_card_alert_styles(rail)
        self.assertTrue(seen["pressure_card"])

    def test_delta_text_colour_is_immediate(self) -> None:
        from foxdash_lite.formatting import RED, metric_state_style

        self.assertEqual(metric_state_style("boost_delta", -300.0), RED)
        self.assertEqual(metric_state_style("air_delta", -30.0), RED)


class LambdaTrendTests(unittest.TestCase):
    """Final review: no stale lambda arrow across fuel cut or warm-up."""

    def test_saturation_and_warm_up_clear_the_lambda_history(self) -> None:
        from foxdash_lite.app import TrendTracker

        tracker = TrendTracker()
        snap = lambda lam, ready=True: TelemetrySnapshot(timestamp="", sample=0, lambdaValue=lam, lambdaReady=ready)  # noqa: E731
        for lam in (2.0, 2.4, 2.9, 3.5, 4.4):
            tracker.update(snap(lam))
        self.assertEqual(tracker.arrow("lambdaValue"), "↑")
        tracker.update(snap(8.0))
        self.assertEqual(tracker.arrow("lambdaValue"), "→")
        for lam in (1.04, 1.04, 1.04):
            tracker.update(snap(lam, ready=False))
        self.assertEqual(tracker.arrow("lambdaValue"), "→")

    def test_no_arrow_beside_state_readings(self) -> None:
        app = FoxDashApp(state_store=__import__("foxdash_lite.state_store", fromlist=["x"]).DashboardStateStore())
        row = app._lambda_row(TelemetrySnapshot(timestamp="", sample=0, rpm=1500.0, lambdaValue=8.0, lambdaReady=True, injFlow=0.0))
        self.assertNotIn("↑", row[2].plain)
        self.assertNotIn("→", row[2].plain)


if __name__ == "__main__":
    unittest.main()
