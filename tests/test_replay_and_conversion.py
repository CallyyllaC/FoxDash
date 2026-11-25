from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from foxdash_lite.conversion import load_snapshots_from_csv
from foxdash_lite.source_adapters import REPLAY_DISCONTINUITY_S, ReplaySource
from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine
from foxdash_lite.telemetry_engine import build_proxy_values, TelemetryRollingState

MPH_PER_MPS = 2.2369362920544


def _decoded_csv(path: Path, rows: int) -> None:
    """Decoded-core rows 1 s apart, accelerating at exactly 1 m/s²."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "timestamp", "sample", "rpm", "speed_mph", "gear", "accelPedal",
            "turboMeasured", "fuelRailMeasured_bar", "atmospheric", "coolant",
        ])
        writer.writeheader()
        for index in range(rows):
            writer.writerow({
                "timestamp": f"2026-07-03T19:40:{index:02d}.000+01:00",
                "sample": index + 1,
                "rpm": 1800,
                "speed_mph": round(20.0 + index * MPH_PER_MPS, 4),
                "gear": "3",
                "accelPedal": 30,
                "turboMeasured": 1400,
                "fuelRailMeasured_bar": 600,
                "atmospheric": 1010,
                "coolant": 88,
            })


class ReplayTimeBaseTests(unittest.TestCase):
    """R6: replay derivatives must follow log time, not replay speed."""

    def _accelerations(self, path: Path, speed: float, frames: int) -> list[float | None]:
        source = ReplaySource(path, random_start=False, speed=speed)
        engine = CalibratedTelemetryEngine()
        values: list[float | None] = []
        for frame in source.frames(lambda: len(values) >= frames):
            snapshot = engine.process(frame.canonical, timestamp=frame.timestamp, sample=frame.sample,
                                      source_time_s=frame.source_time_s)
            values.append(snapshot.relativeAccel_mps2)
        return values

    def test_source_time_follows_log_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "psa_decoded_core_test.csv"
            _decoded_csv(path, 4)
            source = ReplaySource(path, random_start=False, speed=1000.0)
            times = []
            for frame in source.frames(lambda: len(times) >= 6):
                times.append(frame.source_time_s)
        self.assertEqual(times[:4], [0.0, 1.0, 2.0, 3.0])
        # Wrap-around back to the first row is a discontinuity, never motion.
        self.assertEqual(times[4], 3.0 + REPLAY_DISCONTINUITY_S)

    def test_acceleration_is_independent_of_replay_speed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "psa_decoded_core_test.csv"
            _decoded_csv(path, 6)
            fast = self._accelerations(path, 1000.0, 6)
        self.assertIsNone(fast[0])
        for value in fast[1:]:
            self.assertAlmostEqual(value, 1.0, places=3)


class ConversionUsesLiveScoringTests(unittest.TestCase):
    """R5: convert-log must publish the same calibrated scores as live."""

    def test_converted_scores_match_calibrated_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "psa_decoded_core_test.csv"
            _decoded_csv(path, 5)
            converted = load_snapshots_from_csv(path)
            engine = CalibratedTelemetryEngine()
            with path.open(encoding="utf-8") as handle:
                from foxdash_lite.telemetry_engine import canonical_from_decoded_row, parse_timestamp_seconds
                expected = []
                for index, row in enumerate(csv.DictReader(handle), 1):
                    expected.append(engine.process(
                        canonical_from_decoded_row(row), timestamp=row["timestamp"], sample=index,
                        source_time_s=parse_timestamp_seconds(row["timestamp"], float(index)),
                    ))
        self.assertEqual([s.efficiencyScore for s in converted], [s.efficiencyScore for s in expected])
        self.assertEqual([s.moodScore for s in converted], [s.moodScore for s in expected])
        self.assertTrue(all(s.engineDemandProxy is not None for s in converted))


class PedalFallbackTests(unittest.TestCase):
    """R7: the documented driver-demand fallback uses the canonical names."""

    def test_mirror_used_when_pedal_missing(self) -> None:
        values = build_proxy_values(
            {"rpm": 1500.0, "speed_mph": 30.0, "accelPedal": None, "driverDemandMirrorC9": 42.0},
            TelemetryRollingState(), 0.0,
        )
        self.assertEqual(values["pedalProxy"], 42.0)

    def test_pedal_still_preferred(self) -> None:
        values = build_proxy_values(
            {"accelPedal": 10.0, "driverDemandMirrorC9": 42.0, "driverDemandMirrorCA": 43.0},
            TelemetryRollingState(), 0.0,
        )
        self.assertEqual(values["pedalProxy"], 10.0)


if __name__ == "__main__":
    unittest.main()
