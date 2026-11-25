from __future__ import annotations

import unittest
from unittest import mock

from foxdash_lite import obd_reader
from foxdash_lite.obd_reader import ObdReaderConfig, PsaObdReader

RECORDED_21CD = "688101161FF03250049\r688210000FF00000022\r6882200CD02FA\r\r>"


class ScriptedElm:
    """ELM stand-in: silent ('CAN ERROR', as recorded with the bus asleep) or answering."""

    def __init__(self, answering: bool) -> None:
        self.answering = answering
        self.closed = False

    def command(self, command: str, *, timeout: float) -> tuple[str, float]:
        if command == "21CD8001" and self.answering:
            return RECORDED_21CD, 1.0
        if command.startswith("21"):
            return "CAN ERROR\r\r>", 1.0
        return "OK\r\r>", 1.0

    def close(self) -> None:
        self.closed = True


class SilentEcuRecoveryTests(unittest.TestCase):
    def _run(self, elms: list[ScriptedElm], *, polls: int, limit: int = 3):
        config = ObdReaderConfig(connect_retry_delay_seconds=0.0, poll_interval_ms=0, silent_polls_before_reinit=limit)
        reader = PsaObdReader(config)
        connects: list[ScriptedElm] = []
        results = []
        errors: list[str] = []

        def connect(_on_attempt, _on_error, _attempt):
            elm = elms[min(len(connects), len(elms) - 1)]
            connects.append(elm)
            reader._elm = elm  # type: ignore[assignment]

        def on_poll(result):
            if result.poll_total_count:
                results.append(result)

        reader._connect_once = connect  # type: ignore[method-assign]
        with mock.patch.object(obd_reader.time, "sleep", lambda _s: None):
            reader.run_forever(
                lambda: len(results) >= polls,
                on_connection_attempt=lambda _event: None,
                on_poll=on_poll,
                on_error=errors.append,
            )
        return connects, results, errors

    def test_silent_ecu_triggers_reinitialisation(self) -> None:
        silent, recovered = ScriptedElm(False), ScriptedElm(True)
        connects, results, errors = self._run([silent, recovered], polls=5, limit=3)
        self.assertEqual(connects, [silent, recovered])
        self.assertTrue(silent.closed)
        self.assertTrue(any("ECU silent for 3 polls" in message for message in errors))
        self.assertEqual(results[-1].poll_ok_count, 1)

    def test_partially_answering_ecu_is_not_reinitialised(self) -> None:
        answering = ScriptedElm(True)
        connects, results, errors = self._run([answering], polls=10, limit=3)
        self.assertEqual(connects, [answering])
        self.assertFalse(errors)

    def test_zero_limit_disables_the_watchdog(self) -> None:
        silent = ScriptedElm(False)
        connects, results, errors = self._run([silent], polls=10, limit=0)
        self.assertEqual(len(connects), 1)


if __name__ == "__main__":
    unittest.main()
