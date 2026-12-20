"""Bounded single-feed SQLite journal: commit a complete valid batch or none."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from capture_contract import MAX_SNAPSHOTS, ReplayError
from transitfeedwatch import MAX_BYTES, normalize_capture, replay

APP_ID = 0x54465731  # TFW1
SCHEMA_VERSION = 1
TABLE = "CREATE TABLE captures (observed_at INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
MAX_HISTORY_BYTES = MAX_BYTES


def canonical(raw: Any) -> tuple[int, str]:
    at, header_ts, vehicles = normalize_capture(raw)
    header = {"gtfsRealtimeVersion": "2.0", "timestamp": header_ts}
    if header_ts is None:
        del header["timestamp"]
    feed = {"header": header, "entity": [
        {"id": identifier, "vehicle": {} if ts is None else {"timestamp": ts}}
        for identifier, ts in vehicles
    ]}
    return at, json.dumps({"observed_at": at, "feed": feed},
                          sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def prepare(captures: Any) -> list[tuple[int, str]]:
    if not isinstance(captures, list) or not 1 <= len(captures) <= MAX_SNAPSHOTS:
        raise ReplayError(f"captures must be a list with 1..{MAX_SNAPSHOTS} entries")
    prepared = []
    for index, raw in enumerate(captures, 1):
        try:
            prepared.append(canonical(raw))
        except ReplayError as exc:
            raise ReplayError(f"capture {index}: {exc}") from exc
    return prepared


def check_schema(db: sqlite3.Connection) -> None:
    ident = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    schema = db.execute("SELECT type, name, sql FROM sqlite_schema").fetchall()
    if ident != APP_ID or version != SCHEMA_VERSION or schema != [("table", "captures", TABLE)]:
        raise ReplayError("not a supported TransitFeedWatch history database")


def read_rows(db: sqlite3.Connection) -> dict[int, str]:
    count, size = db.execute("SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM captures").fetchone()
    if count > MAX_SNAPSHOTS or size > MAX_HISTORY_BYTES:
        raise ReplayError("stored history exceeds bounds")
    rows = dict(db.execute("SELECT observed_at, payload FROM captures ORDER BY observed_at"))
    for at, payload in rows.items():
        try:
            if canonical(json.loads(payload)) != (at, payload):
                raise ReplayError("stored history is not canonical")
        except (ValueError, TypeError, RecursionError) as exc:
            raise ReplayError("invalid stored history record") from exc
    return rows


def plan(existing: dict[int, str], incoming: list[tuple[int, str]]) -> tuple[list[tuple[int, str]], dict[str, Any]]:
    latest = max(existing, default=0)
    combined = dict(existing)
    additions = []
    size = sum(map(len, existing.values()))
    for at, payload in incoming:
        if at in combined:
            if combined[at] != payload:
                raise ReplayError("contradictory duplicate capture time")
            continue
        if at <= latest:
            raise ReplayError("new capture times must increase")
        latest = at
        size += len(payload)
        if len(combined) >= MAX_SNAPSHOTS or size > MAX_HISTORY_BYTES:
            raise ReplayError("history full; retain the database and start a new history explicitly")
        combined[at] = payload
        additions.append((at, payload))
    if not combined:
        raise ReplayError("history is empty")
    return additions, replay([json.loads(payload) for _, payload in sorted(combined.items())])


def update_history(path: Path, captures: Any = None) -> dict[str, Any]:
    incoming = [] if captures is None else prepare(captures)
    # Only create a file after validating an initial batch; never silently replace existing files.
    if captures is not None and not path.exists():
        plan({}, incoming)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            created = False
        else:
            os.close(fd)
            created = True
    else:
        created = False
    # URI mode prevents accidental creation on read or after a disappearing file.
    mode = "ro" if captures is None else "rw"
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True,
                             timeout=5, isolation_level=None)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN" if captures is None else "BEGIN IMMEDIATE")
            if created:
                db.execute(TABLE)
                db.execute(f"PRAGMA application_id={APP_ID}")
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            check_schema(db)
            additions, report = plan(read_rows(db), incoming)
            if additions:
                db.executemany("INSERT INTO captures(observed_at,payload) VALUES (?,?)", additions)
            db.commit()
            return report
        finally:
            db.close()  # Uncommitted work is rolled back on failure.
    except sqlite3.Error as exc:
        raise ReplayError("history database could not be read or committed") from exc
