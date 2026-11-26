from __future__ import annotations

import contextlib
import csv
import datetime as dt
import json
import os
import threading
import time
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from .psa_protocol import (
    CANONICAL_COLUMN_NAMES,
    CONNECTION_COLUMNS,
    DECODE_CHANGE_COLUMNS,
    RAW_COLUMNS,
    UnknownTracker,
    change_field_id,
    change_field_schema,
    diagnostic_value,
    write_final_values,
)
from .log_archive import CleanupSummary, cleanup_completed_journeys, safe_session_id
from .log_format import CompactDictWriter, status_schema
from .runtime_types import ConnectionAttemptEvent, EnvironmentSnapshot, PsaPollResult, RawObdEvent
from .session_identity import session_sequence_from_id
from .telemetry import DISPLAY_FIELD_NAMES, TelemetrySnapshot


def _session_stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d_%H%M%S")


_cleanup_lock = threading.Lock()
_active_session_ids: set[str] = set()


def _row_of(obj: Any, names: tuple[str, ...]) -> dict[str, Any]:
    """Shallow ``asdict`` for flat dataclasses (``asdict`` deep-copies)."""
    return {name: getattr(obj, name) for name in names}


_RAW_EVENT_FIELDS = tuple(field.name for field in fields(RawObdEvent))
_SNAPSHOT_FIELDS = tuple(field.name for field in fields(TelemetrySnapshot))


def _journey_fuel_line(litres: Any, km: Any, run_s: Any) -> str:
    """Journey fuel total for the session notes (calculated from injection)."""
    def num(value: Any, places: int) -> str:
        return f"{value:.{places}f}" if isinstance(value, (int, float)) else "--"
    return f"journey_fuel_l={num(litres, 3)} journey_distance_km={num(km, 2)} engine_running_s={num(run_s, 0)}"


ENVIRONMENT_COLUMNS = [
    "updated_at", "sample",
    "ambient_lux_raw", "ambient_lux_filtered",
    "sensor_ok", "light_state", "sensor_bus", "sensor_address", "sensor_error",
]


DEFAULT_FSYNC_INTERVAL_S = 5.0


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


class TelemetryLogger:
    """Session recorder. Receives events; never talks to OBD or UI.

    Durability (owner decision D1, 2026-11-25): every logged event (one poll,
    one snapshot, one ambient sample) hands its rows to the OS when it ends,
    so a crash of FoxDash itself loses at most the event in progress. Forcing
    those rows onto the SD card (fsync) happens on a background syncer every
    ``fsync_interval_s`` seconds (default 5) for every stream written since
    the previous sync, and unconditionally when the journey is finalised by
    ``close()`` (normal exit and the ignition shutdown sequence). An
    unexpected power loss can therefore lose up to ~5 s of rows (plus the
    filesystem's own commit delay); the reader thread never waits for the SD
    card.
    """

    def __init__(
        self,
        log_dir: str | Path | None = None,
        *,
        fsync_interval_s: float | None = DEFAULT_FSYNC_INTERVAL_S,
    ) -> None:
        self.log_dir = Path(log_dir) if log_dir is not None else Path.home() / "CarOBD" / "logs"
        # None or <= 0 disables the background syncer (tests, tools); close()
        # still forces a full sync.
        self.fsync_interval_s = float(fsync_interval_s) if fsync_interval_s and fsync_interval_s > 0 else None
        self._handles: dict[str, Any] = {}
        self._writers: dict[str, csv.DictWriter] = {}
        self._counts: dict[str, int] = {}
        self._tracker = UnknownTracker()
        self._last_values: dict[tuple[str, str], Any] = {}
        self._last_decoded: dict[str, dict[str, dict[str, Any]]] = {}
        # Latest (litres, km, engine-running s) journey totals for the notes.
        self._journey_fuel: tuple[Any, Any, Any] | None = None
        self.paths: dict[str, Path] = {}
        self._unknown_header: list[str] | None = None
        self._lock = threading.RLock()
        self.cleanup_summary = CleanupSummary()
        self._session_id = ""
        self._cleanup_thread: threading.Thread | None = None
        self.write_errors: dict[str, int] = {}
        self._dirty: set[str] = set()
        self._sync_lock = threading.Lock()  # held while fsyncing; close() takes it before closing fds
        self._sync_stop = threading.Event()
        self._sync_thread: threading.Thread | None = None
        self.fsync_count = 0
        self._batch_state = threading.local()
        self._closed = False
        self._unknown_pending: list[dict[str, Any]] = []
        self._unknown_header_set: set[str] = set()
        self._unknown_overflow_noted = False
        self._unknown_pending_since: float | None = None

    def start(self, *, source_name: str, session_id: str = "", boot_id: str = "", session_started_at: str = "") -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = safe_session_id(session_id or _session_stamp())
        sequence = session_sequence_from_id(session_id or stamp)
        # Register the new session before opening any files or starting cleanup.
        # Archiving can take minutes on the Pi when a large backlog exists, so
        # it must never sit on the UI's synchronous startup path.
        with _cleanup_lock:
            _active_session_ids.add(stamp)
            self._session_id = stamp
        names = {
            "raw": f"psa_raw_blocks_{stamp}.csv",
            "connection": f"psa_connection_attempts_{stamp}.csv",
            "decoded": f"psa_decoded_core_{stamp}.csv",
            "changes": f"psa_decode_changes_{stamp}.csv",
            "unknown": f"psa_unknown_timeseries_{stamp}.csv",
            "unknown_report": f"psa_unknown_report_{stamp}.csv",
            "ui": f"psa_ui_display_values_{stamp}.csv",
            "ambient": f"psa_ambient_light_{stamp}.csv",
            "final": f"psa_final_values_{stamp}.csv",
            "text": f"psa_session_{stamp}.txt",
            "schema": f"psa_schema_{stamp}.json",
        }
        self.paths = {key: self.log_dir / name for key, name in names.items()}
        self._open_csv("raw", RAW_COLUMNS)
        self._open_csv("connection", CONNECTION_COLUMNS)
        self._open_csv("decoded", ["timestamp", "sample", *CANONICAL_COLUMN_NAMES])
        self._open_csv("changes", DECODE_CHANGE_COLUMNS)
        self._open_csv("ui", DISPLAY_FIELD_NAMES)
        self._open_csv("ambient", ENVIRONMENT_COLUMNS)
        text = open(self.paths["text"], "w", encoding="utf-8", newline="\n", buffering=1)
        self._handles["text"] = text
        text.write(f"FoxDash session started {session_started_at or dt.datetime.now().astimezone().isoformat(timespec='seconds')}\n")
        text.write(f"Session ID: {session_id or stamp}\n")
        if sequence is not None:
            text.write(f"Session Sequence: {sequence}\n")
            text.write("Chronology: session sequence authoritative; wall clock informational\n")
        text.write(f"Boot ID: {boot_id or 'unavailable'}\n")
        text.write(f"Source: {source_name}\n")
        text.write("Logging owns files; reader owns serial; UI owns pixels.\n\n")
        text.write("journey_cleanup scheduled in background\n")
        schema_payload = {
            "schema_version": 2,
            "session_id": session_id or stamp,
            "session_sequence": sequence,
            "boot_id": boot_id or "unavailable",
            "encoding": "utf-8",
            "newline": "\\n",
            "change_fields": change_field_schema(),
            "status_enums": status_schema(),
        }
        self.paths["schema"].write_text(
            json.dumps(schema_payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        self._cleanup_thread = threading.Thread(
            target=self._run_cleanup,
            args=(stamp,),
            name="foxdash-log-cleanup",
            daemon=True,
        )
        self._cleanup_thread.start()
        if self.fsync_interval_s is not None:
            self._sync_thread = threading.Thread(target=self._run_syncer, name="foxdash-log-sync", daemon=True)
            self._sync_thread.start()

    def _run_syncer(self) -> None:
        while not self._sync_stop.wait(self.fsync_interval_s):
            self.sync_now()

    def sync_now(self, *, all_streams: bool = False) -> int:
        """fsync streams written since the last sync (or all open streams).

        Safe from any thread that does not already hold ``_lock``: the lock
        order is always ``_sync_lock`` then ``_lock``, so calling this from
        inside a write (or a ``_batch``) would deadlock against the syncer.
        File descriptors are collected under the write lock but fsynced
        outside it, so writers never wait for the SD card; ``_sync_lock``
        keeps close() from closing a descriptor mid-fsync.
        """
        with self._sync_lock:
            with self._lock:
                keys = list(self._handles) if all_streams else [key for key in self._dirty if key in self._handles]
                self._dirty.clear()
                targets = []
                for key in keys:
                    try:
                        targets.append((key, self._handles[key].fileno()))
                    except (OSError, ValueError):
                        continue
            synced = 0
            for key, descriptor in targets:
                try:
                    os.fsync(descriptor)
                    synced += 1
                except OSError as exc:
                    with self._lock:
                        self._record_write_error(key, exc)
            self.fsync_count += synced
            return synced

    def _run_cleanup(self, active_session_id: str) -> None:
        try:
            with _cleanup_lock:
                active_ids = tuple(_active_session_ids)
            summary = cleanup_completed_journeys(
                self.log_dir,
                active_session_id=active_session_id,
                additional_active_session_ids=active_ids,
            )
        except Exception as exc:
            # Archival must never prevent the vehicle logger from running.
            summary = CleanupSummary(failures=[f"cleanup run: {type(exc).__name__}: {exc}"])
        self.cleanup_summary = summary
        self.note(summary.to_log_line())

    def _open_csv(self, key: str, fields: list[str]) -> None:
        # Block-buffered: rows reach the OS once per logged event (one poll,
        # one snapshot), not once per row. See _write/_batch.
        handle = open(self.paths[key], "w", newline="", encoding="utf-8")
        try:
            writer = CompactDictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            handle.flush()
        except BaseException:
            handle.close()
            raise
        self._handles[key] = handle
        self._writers[key] = writer
        self._counts[key] = 0

    def _write(self, key: str, row: dict[str, Any]) -> None:
        # OBD and I²C have separate worker threads. Serialising file writes
        # keeps their session records intact rather than relying on luck and
        # CPython implementation trivia.
        with self._lock:
            writer = self._writers.get(key)
            if writer is None:
                # Closed (shutdown raced a worker) or never opened.
                return
            try:
                writer.writerow(row)
                self._counts[key] += 1
            except (OSError, ValueError) as exc:
                # One failing stream (e.g. a full SD card) must not stop the
                # other streams of the same poll from being attempted.
                self._record_write_error(key, exc)
                return
            batch = getattr(self._batch_state, "keys", None)
            if batch is not None:
                batch.add(key)
            else:
                self._flush_stream(key)

    def _flush_stream(self, key: str) -> None:
        """Hand buffered rows to the OS and mark the stream for the syncer.

        Caller holds the lock. The fsync itself happens on the syncer thread
        (or in close()), never here on the reader thread.
        """
        handle = self._handles.get(key)
        if handle is None:
            return
        try:
            handle.flush()
            self._dirty.add(key)
        except (OSError, ValueError) as exc:
            self._record_write_error(key, exc)

    @contextlib.contextmanager
    def _batch(self):
        """Group the rows of one event so each stream is flushed once."""
        if getattr(self._batch_state, "keys", None) is not None:
            yield
            return
        self._batch_state.keys = set()
        try:
            yield
        finally:
            keys, self._batch_state.keys = self._batch_state.keys, None
            with self._lock:
                for key in keys:
                    self._flush_stream(key)

    def _record_write_error(self, key: str, exc: BaseException) -> None:
        count = self.write_errors.get(key, 0) + 1
        self.write_errors[key] = count
        if count == 1:
            self.note(f"Log stream {key} write failed (further failures counted, not repeated): {type(exc).__name__}: {exc}")

    def note(self, message: str) -> None:
        with self._lock:
            handle = self._handles.get("text")
            if handle is not None and not handle.closed:
                try:
                    handle.write(message.rstrip() + "\n")
                except (OSError, ValueError):
                    pass

    def log_connection_attempt(self, event: ConnectionAttemptEvent) -> None:
        if "connection" not in self._writers:
            return
        self._write("connection", asdict(event))

    def log_poll_result(self, result: PsaPollResult) -> None:
        if "raw" not in self._writers:
            return
        with self._batch():
            self._log_poll_result(result)

    def _log_poll_result(self, result: PsaPollResult) -> None:
        for event in result.raw_events:
            self._write("raw", _row_of(event, _RAW_EVENT_FIELDS))
        if not result.decoded_by_command:
            return

        self._last_decoded = result.decoded_by_command
        self._write("decoded", {"timestamp": result.timestamp, "sample": result.sample, **result.canonical})

        for command, body in result.bodies_by_command.items():
            self._tracker.update_body(command, body)
        unknown_row = {"timestamp": result.timestamp, "sample": result.sample, **self._tracker.unknown_row(result.bodies_by_command)}
        self._log_unknown_row(result, unknown_row)

        for command, decoded in result.decoded_by_command.items():
            for field_name, item in decoded.items():
                if item.get("alias_for"):
                    continue
                key = (command, field_name)
                new_value = item.get("value")
                old_value = self._last_values.get(key)
                if old_value != new_value:
                    delta: Any = ""
                    if isinstance(old_value, (int, float)) and isinstance(new_value, (int, float)):
                        delta = new_value - old_value
                    field = item["field"]
                    self._write("changes", {
                        "timestamp": result.timestamp, "sample": result.sample,
                        "field_id": change_field_id(command, field_name),
                        "old": "" if old_value is None else old_value,
                        "new": new_value, "delta": delta,
                        "raw_value": diagnostic_value(item.get("raw"), field),
                    })
                self._last_values[key] = new_value

    # Rows buffered while waiting for a poll in which every polled command
    # answered, so the header covers every command rather than whichever
    # answered first. Bounded in rows and in time (the buffer exists only in
    # RAM until the file opens): after either limit the union seen so far wins.
    UNKNOWN_HEADER_MAX_PENDING = 200
    UNKNOWN_HEADER_MAX_WAIT_S = 30.0

    @staticmethod
    def _union_header(rows: list[dict[str, Any]]) -> list[str]:
        names = {name for row in rows for name in row} - {"timestamp", "sample"}
        return ["timestamp", "sample", *sorted(names)]

    def _log_unknown_row(self, result: PsaPollResult, row: dict[str, Any]) -> None:
        # One locked block decides and opens the stream, so a concurrent
        # close() can never open the file twice or strand buffered rows.
        with self._lock:
            if self._closed:
                return
            if self._unknown_header is not None:
                self._write_unknown(row)
                return
            polled = {event.command for event in result.raw_events if event.phase == "poll"}
            complete = bool(polled) and polled.issubset(result.bodies_by_command)
            now = time.monotonic()
            if self._unknown_pending_since is None:
                self._unknown_pending_since = now
            self._unknown_pending.append(row)
            waited = now - self._unknown_pending_since
            if (not complete and len(self._unknown_pending) < self.UNKNOWN_HEADER_MAX_PENDING
                    and waited < self.UNKNOWN_HEADER_MAX_WAIT_S):
                return
            header = list(row) if complete else self._union_header(self._unknown_pending)
            self._open_unknown_locked(header)

    def _open_unknown_locked(self, header: list[str]) -> bool:
        """Open the unknown stream and drain the buffer. Caller holds the lock.

        A failed open (e.g. a full SD card) is recorded, keeps the newest
        buffered rows and is retried on the next poll, like the other streams.
        """
        try:
            self._open_csv("unknown", header)
        except (OSError, ValueError) as exc:
            self._record_write_error("unknown", exc)
            del self._unknown_pending[:-self.UNKNOWN_HEADER_MAX_PENDING]
            return False
        self._unknown_header = header
        self._unknown_header_set = set(header)
        pending, self._unknown_pending = self._unknown_pending, []
        self._unknown_pending_since = None
        for item in pending:
            self._write_unknown(item)
        return True

    def _write_unknown(self, row: dict[str, Any]) -> None:
        if not self._unknown_overflow_noted:
            missing = [name for name in row if name not in self._unknown_header_set]
            if missing:
                self._unknown_overflow_noted = True
                self.note(f"Unknown-byte columns outside the journey header were not logged: {' '.join(missing[:16])}")
        self._write("unknown", row)

    def log_snapshot(self, snapshot: TelemetrySnapshot) -> None:
        if isinstance(snapshot.journeyFuel_l, (int, float)):
            self._journey_fuel = (snapshot.journeyFuel_l, snapshot.journeyDistance_km, snapshot.journeyRunTime_s)
        if "ui" in self._writers:
            self._write("ui", _row_of(snapshot, _SNAPSHOT_FIELDS))

    def log_environment(self, environment: EnvironmentSnapshot) -> None:
        if "ambient" in self._writers:
            self._write("ambient", asdict(environment))

    def _flush_unknown_pending(self) -> None:
        """Short journey that never saw a complete poll: keep what it has."""
        with self._lock:
            if self._closed or self._unknown_header is not None or not self._unknown_pending:
                return
            if "raw" not in self._writers:
                return
            self._open_unknown_locked(self._union_header(self._unknown_pending))

    def close(self) -> None:
        self._sync_stop.set()
        if self._sync_thread is not None and self._sync_thread is not threading.current_thread():
            self._sync_thread.join(timeout=5.0)
        try:
            self._flush_unknown_pending()
            if self._last_decoded:
                write_final_values(str(self.paths["final"]), self._last_decoded)
            self._tracker.write_report(str(self.paths["unknown_report"]))
            if self._journey_fuel is not None:
                self.note(_journey_fuel_line(*self._journey_fuel))
            self.note(f"\nSession stopped {dt.datetime.now().astimezone().isoformat(timespec='seconds')}")
            for key, path in self.paths.items():
                self.note(f"{key}={path}")
        finally:
            # Journey finalisation: force every stream and the summary files
            # onto the card before the handles close (D1).
            with self._lock:
                for handle in self._handles.values():
                    try:
                        handle.flush()
                    except (OSError, ValueError):
                        pass
            self.sync_now(all_streams=True)
            for key in ("final", "unknown_report"):
                path = self.paths.get(key)
                if path is not None and path.exists():
                    try:
                        with open(path, "ab") as handle:
                            os.fsync(handle.fileno())
                            self.fsync_count += 1
                    except OSError:
                        pass
            with self._sync_lock, self._lock:
                self._closed = True
                for handle in list(self._handles.values()):
                    try:
                        handle.close()
                    except Exception:
                        pass
                self._handles.clear()
                self._writers.clear()
            _fsync_directory(self.log_dir)
            with _cleanup_lock:
                _active_session_ids.discard(self._session_id)
            self._session_id = ""
