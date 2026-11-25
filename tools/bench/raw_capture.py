"""Load recorded ``psa_raw_blocks_*`` captures for offline replay and benchmarks.

A raw-block capture stores, for every poll, the exact text the ELM adapter
returned for each PSA command.  Feeding that text back through
``PsaObdReader`` exercises the real ISO-TP parsing, decoding, logging, engine
and UI paths without a car or a serial port.  Originals are only ever read.
"""

from __future__ import annotations

import csv
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from foxdash_lite.log_archive import ArchiveTextReader  # noqa: E402

csv.field_size_limit(16 * 1024 * 1024)


@dataclass(frozen=True)
class RecordedPoll:
    sample: int
    timestamps: dict[str, str]
    responses: dict[str, str]  # command -> exact raw ELM text


def iter_polls(path: str | Path) -> Iterator[RecordedPoll]:
    """Yield polls grouped by sample number, in file order."""
    current: int | None = None
    stamps: dict[str, str] = {}
    responses: dict[str, str] = {}
    with ArchiveTextReader(path, member_prefix="psa_raw_blocks_") as handle:
        for row in csv.DictReader(handle):
            if row.get("phase") != "poll":
                continue
            try:
                sample = int(row.get("sample") or 0)
            except ValueError:
                continue
            if current is not None and sample != current and responses:
                yield RecordedPoll(current, stamps, responses)
                stamps, responses = {}, {}
            current = sample
            command = row.get("command", "")
            responses[command] = row.get("raw", "")
            stamps[command] = row.get("timestamp", "")
    if current is not None and responses:
        yield RecordedPoll(current, stamps, responses)


def load_polls(path: str | Path, limit: int | None = None) -> list[RecordedPoll]:
    polls: list[RecordedPoll] = []
    for poll in iter_polls(path):
        polls.append(poll)
        if limit is not None and len(polls) >= limit:
            break
    return polls


class RecordedElm:
    """Stand-in for ``ElmConnection`` that answers from a recorded capture.

    ``begin_poll`` selects which recorded poll answers the next commands.  A
    command missing from that poll answers ``NO DATA`` exactly as an ELM327
    would when the ECU stays silent.
    """

    def __init__(self) -> None:
        self._responses: dict[str, str] = {}

    def begin_poll(self, poll: RecordedPoll) -> None:
        self._responses = poll.responses

    def command(self, command: str, *, timeout: float) -> tuple[str, float]:
        return self._responses.get(command, "NO DATA\r\r>"), 0.0

    def close(self) -> None:
        pass


def recorded_reader(elm: RecordedElm):
    """A ``PsaObdReader`` wired to ``elm`` instead of a serial port."""
    from foxdash_lite.obd_reader import PsaObdReader

    reader = PsaObdReader()
    reader._elm = elm  # type: ignore[assignment]
    reader._port = "recorded"
    return reader
