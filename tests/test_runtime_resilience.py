from __future__ import annotations

import csv
import errno
import tempfile
import unittest
from pathlib import Path

from foxdash_lite.runtime import FoxDashRuntime, RuntimeConfig
from foxdash_lite.runtime_types import EnvironmentSnapshot, PsaPollResult, RawObdEvent
from foxdash_lite.telemetry_logger import TelemetryLogger


POLLED = ("21C98001", "21CA8001", "21CB8001", "21CC8001", "21CD8001")


def _raw_event(command: str, ok: bool = True) -> RawObdEvent:
    return RawObdEvent("2026-07-03T19:39:02.000+01:00", 1, "poll", "engine", command, ok, 90.0,
                       "", "", "", None, "ok" if ok else "no hex frames", "")


def _poll(sample: int, bodies: dict[str, bytes]) -> PsaPollResult:
    from foxdash_lite.psa_protocol import build_canonical, decode_body

    decoded = {command: decode_body(command, body) for command, body in bodies.items()}
    canonical = build_canonical(decoded) if decoded else {}
    canonical.update({"timestamp": f"2026-07-03T19:39:{sample:02d}.000+01:00", "sample": sample})
    return PsaPollResult(
        timestamp=canonical["timestamp"], sample=sample, canonical=canonical,
        decoded_by_command=decoded, bodies_by_command=dict(bodies),
        raw_events=[_raw_event(command, command in bodies) for command in POLLED],
        poll_ok_count=len(bodies), poll_total_count=len(POLLED), parse_issues=[],
        port="test", adapter_identity="ELM327",
    )


BODIES = {
    "21C98001": bytes(44),
    "21CA8001": bytes(44),
    "21CB8001": bytes(37),
    "21CC8001": bytes.fromhex("032500A0019A00CD00000032FFFFFF8F1388138813884801FF00FF0103"),
    "21CD8001": bytes.fromhex("032500490000FF0000002200CD02FA"),
}


def _no_space(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


class RuntimeLoggingIsolationTests(unittest.TestCase):
    """R1: a logging failure must never look like an adapter fault."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.runtime = FoxDashRuntime(RuntimeConfig(source="live", log_dir=self._tmp.name, enable_i2c=False))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_disk_during_poll_logging_still_publishes_telemetry(self) -> None:
        self.runtime.logger.log_poll_result = _no_space  # type: ignore[method-assign]
        self.runtime.logger.log_snapshot = _no_space  # type: ignore[method-assign]
        before = self.runtime.store.latest().sequence
        # Before the fix this raised, and PsaObdReader.run_forever treats any
        # exception from on_poll as a serial fault: close + re-initialise.
        self.runtime._on_live_poll(_poll(1, BODIES))
        state = self.runtime.store.latest()
        self.assertGreater(state.sequence, before)
        self.assertEqual(state.telemetry.obdConnection, "live")
        self.assertEqual(state.telemetry.rpm, 0x0325)

    def test_engine_error_reports_status_without_raising(self) -> None:
        def broken(*_args, **_kwargs):
            raise ZeroDivisionError("scoring bug")

        self.runtime.engine.process = broken  # type: ignore[method-assign]
        self.runtime._on_live_poll(_poll(1, BODIES))
        self.assertEqual(self.runtime.store.latest().telemetry.obdConnection, "error")

    def test_ambient_logging_failure_does_not_reach_sensor_worker(self) -> None:
        self.runtime.logger.log_environment = _no_space  # type: ignore[method-assign]
        self.runtime._publish_environment(EnvironmentSnapshot(ambient_lux_raw=12.0, sensor_ok=True, light_state="measuring"))
        self.assertEqual(self.runtime.store.latest().environment.ambient_lux_raw, 12.0)


class LoggerStreamIsolationTests(unittest.TestCase):
    def test_one_failing_stream_does_not_stop_the_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logger = TelemetryLogger(tmp)
            logger.start(source_name="test", session_id="S00000001-20260101_000000-aaaaaa")
            logger._cleanup_thread.join()
            logger._writers["raw"].writerow = _no_space  # type: ignore[method-assign]
            logger.log_poll_result(_poll(1, BODIES))
            self.assertEqual(logger.write_errors.get("raw"), len(POLLED))
            logger.close()
            with open(logger.paths["decoded"], encoding="utf-8") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 1)

    def test_writes_after_close_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logger = TelemetryLogger(tmp)
            logger.start(source_name="test", session_id="S00000001-20260101_000000-aaaaaa")
            logger._cleanup_thread.join()
            logger.close()
            logger.log_poll_result(_poll(2, BODIES))
            logger._write("ui", {"timestamp": "x"})
            logger.note("late")
            self.assertFalse(logger._handles)


class UnknownHeaderTests(unittest.TestCase):
    """R3: the unknown-byte header must not depend on the first poll alone."""

    def _rows(self, polls: list[PsaPollResult]) -> tuple[list[str], list[dict[str, str]]]:
        with tempfile.TemporaryDirectory() as tmp:
            logger = TelemetryLogger(tmp)
            logger.start(source_name="test", session_id="S00000001-20260101_000000-aaaaaa")
            logger._cleanup_thread.join()
            for poll in polls:
                logger.log_poll_result(poll)
            logger.close()
            with open(logger.paths["unknown"], encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                return list(reader.fieldnames or []), list(reader)

    def test_command_missing_from_first_poll_is_still_logged(self) -> None:
        partial = {key: value for key, value in BODIES.items() if key != "21CD8001"}
        header, rows = self._rows([_poll(1, partial), _poll(2, BODIES), _poll(3, BODIES)])
        self.assertTrue(any(name.startswith("21CD8001_b") for name in header))
        self.assertEqual(len(rows), 3)
        self.assertEqual([row["sample"] for row in rows], ["1", "2", "3"])
        self.assertEqual(rows[0]["21CD8001_b06"], "")
        self.assertNotEqual(rows[1]["21CD8001_b06"], "")

    def test_short_journey_without_a_complete_poll_keeps_its_rows(self) -> None:
        partial = {key: value for key, value in BODIES.items() if key != "21CD8001"}
        header, rows = self._rows([_poll(1, partial)])
        self.assertEqual(len(rows), 1)
        self.assertTrue(any(name.startswith("21CC8001_b") for name in header))


class LoggerBatchingTests(unittest.TestCase):
    """P1 + D1: rows reach the OS at the end of each event; fsync happens on
    the background syncer every few seconds and is forced at finalisation."""

    def _start(self, tmp, interval):
        logger = TelemetryLogger(tmp, fsync_interval_s=interval)
        logger.start(source_name="test", session_id="S00000001-20260101_000000-aaaaaa")
        logger._cleanup_thread.join()
        return logger

    def test_poll_rows_are_on_disk_without_fsync_on_the_reader_thread(self) -> None:
        from unittest import mock
        import foxdash_lite.telemetry_logger as logger_module

        with tempfile.TemporaryDirectory() as tmp:
            logger = self._start(tmp, None)
            with mock.patch.object(logger_module.os, "fsync") as fsync:
                logger.log_poll_result(_poll(1, BODIES))
                with open(logger.paths["raw"], encoding="utf-8") as handle:
                    self.assertEqual(len(list(csv.DictReader(handle))), len(POLLED))
                with open(logger.paths["decoded"], encoding="utf-8") as handle:
                    self.assertEqual(len(list(csv.DictReader(handle))), 1)
                fsync.assert_not_called()
                self.assertIn("raw", logger._dirty)
                # The syncer pass fsyncs exactly the streams written since the last pass.
                dirty = set(logger._dirty)
                self.assertEqual(dirty, {"raw", "decoded", "changes", "unknown"})
                self.assertEqual(logger.sync_now(), len(dirty))
                self.assertFalse(logger._dirty)
            logger.close()

    def test_background_syncer_runs_on_its_interval(self) -> None:
        import time as time_module

        with tempfile.TemporaryDirectory() as tmp:
            logger = self._start(tmp, 0.05)
            logger.log_poll_result(_poll(1, BODIES))
            deadline = time_module.monotonic() + 3.0
            while logger.fsync_count == 0 and time_module.monotonic() < deadline:
                time_module.sleep(0.02)
            self.assertGreater(logger.fsync_count, 0)
            self.assertEqual(logger._sync_thread.name, "foxdash-log-sync")
            logger.close()
            self.assertFalse(logger._sync_thread.is_alive())

    def test_close_forces_every_stream_and_summary_file_to_disk(self) -> None:
        from unittest import mock
        import foxdash_lite.telemetry_logger as logger_module

        with tempfile.TemporaryDirectory() as tmp:
            logger = self._start(tmp, 3600.0)  # syncer would not run during the test
            logger.log_poll_result(_poll(1, BODIES))
            open_streams = len(logger._handles)
            with mock.patch.object(logger_module.os, "fsync") as fsync:
                logger.close()
            # every open stream + final values + unknown report
            self.assertGreaterEqual(fsync.call_count, open_streams + 2)

    def test_fsync_failure_is_recorded_not_raised(self) -> None:
        from unittest import mock
        import foxdash_lite.telemetry_logger as logger_module

        with tempfile.TemporaryDirectory() as tmp:
            logger = self._start(tmp, None)
            logger.log_poll_result(_poll(1, BODIES))
            with mock.patch.object(logger_module.os, "fsync", side_effect=OSError(errno.EIO, "I/O error")):
                logger.sync_now()
            self.assertGreaterEqual(logger.write_errors.get("raw", 0), 1)
            logger.close()


class UnknownStreamRobustnessTests(unittest.TestCase):
    """Code review of R3: failed opens retry, the buffer is time-bounded,
    and close() cannot open the stream a second time."""

    def _logger(self, tmp):
        logger = TelemetryLogger(tmp)
        logger.start(source_name="test", session_id="S00000001-20260101_000000-aaaaaa")
        logger._cleanup_thread.join()
        return logger

    def test_failed_first_open_is_retried_and_keeps_rows(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            logger = self._logger(tmp)
            original = logger._open_csv
            calls = {"n": 0}

            def flaky(key, fields):
                if key == "unknown" and calls["n"] == 0:
                    calls["n"] += 1
                    raise OSError(errno.ENOSPC, "No space left on device")
                return original(key, fields)

            with mock.patch.object(logger, "_open_csv", side_effect=flaky):
                logger.log_poll_result(_poll(1, BODIES))  # must not raise
                logger.log_poll_result(_poll(2, BODIES))
            self.assertEqual(logger.write_errors.get("unknown"), 1)
            logger.close()
            with open(logger.paths["unknown"], encoding="utf-8") as handle:
                self.assertEqual([row["sample"] for row in csv.DictReader(handle)], ["1", "2"])
            with open(logger.paths["changes"], encoding="utf-8") as handle:
                self.assertIn("1", {row["sample"] for row in csv.DictReader(handle)})

    def test_incomplete_polls_are_written_after_the_time_cap(self) -> None:
        from unittest import mock
        import foxdash_lite.telemetry_logger as logger_module

        partial = {key: value for key, value in BODIES.items() if key != "21CD8001"}
        with tempfile.TemporaryDirectory() as tmp:
            logger = self._logger(tmp)
            clock = {"now": 100.0}
            with mock.patch.object(logger_module.time, "monotonic", lambda: clock["now"]):
                logger.log_poll_result(_poll(1, partial))
                self.assertIsNone(logger._unknown_header)
                clock["now"] += TelemetryLogger.UNKNOWN_HEADER_MAX_WAIT_S
                logger.log_poll_result(_poll(2, partial))
            self.assertIsNotNone(logger._unknown_header)
            with open(logger.paths["unknown"], encoding="utf-8") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 2)
            logger.close()

    def test_close_flush_then_late_row_opens_once(self) -> None:
        from unittest import mock

        partial = {key: value for key, value in BODIES.items() if key != "21CD8001"}
        with tempfile.TemporaryDirectory() as tmp:
            logger = self._logger(tmp)
            logger.log_poll_result(_poll(1, partial))
            with mock.patch.object(logger, "_open_csv", wraps=logger._open_csv) as opened:
                logger._flush_unknown_pending()            # close() path
                logger.log_poll_result(_poll(2, BODIES))    # reader still running
                unknown_opens = [c for c in opened.call_args_list if c.args[0] == "unknown"]
            self.assertEqual(len(unknown_opens), 1)
            logger.close()
            with open(logger.paths["unknown"], encoding="utf-8") as handle:
                self.assertEqual([row["sample"] for row in csv.DictReader(handle)], ["1", "2"])


if __name__ == "__main__":
    unittest.main()
