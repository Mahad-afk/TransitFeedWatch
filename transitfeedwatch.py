"""Replay captured vehicle-position freshness; deliberately not a full GTFS validator."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from capture_contract import MAX_ENTITIES, MAX_SNAPSHOTS, ReplayError, obj

MAX_BYTES = 2 * 1024 * 1024
VEHICLE_MAX_AGE = 90
HEADER_MAX_AGE = 30  # Operational freshness threshold, not a header conformance rule.
MAX_EPOCH = 253402300799  # End of year 9999; avoid unbounded integer inputs.


def object_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise ReplayError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value: str) -> None:
    raise ReplayError(f"invalid JSON constant: {value}")


def epoch(value: Any, field: str) -> int:
    # Protobuf JSON serializes uint64 as a decimal string. Also accept integers.
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 12:
        value = int(value)
    if type(value) is not int or not 0 < value <= MAX_EPOCH:
        raise ReplayError(f"{field} must be a positive Unix timestamp in seconds")
    return value


def optional_epoch(data: dict[str, Any], field: str) -> int | None:
    # A missing field is unknown, not timestamp zero or header timestamp.
    return epoch(data["timestamp"], field) if "timestamp" in data else None


def bounded_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ReplayError("entity id must be a non-blank string of <=128 characters without control characters")
    return value


def freshness(timestamp: int | None, at: int, maximum: int) -> dict[str, Any]:
    if timestamp is None:
        return {"status": "unknown", "reason": "missing_timestamp", "age_seconds": None}
    age = at - timestamp
    if age < 0:
        return {"status": "unknown", "reason": "future_timestamp", "age_seconds": None}
    return {"status": "stale" if age > maximum else "fresh", "reason": None, "age_seconds": age}


def observed_freshness(timestamp: int | None, at: int, maximum: int,
                       previous: int | None) -> tuple[dict[str, Any], int | None]:
    result = freshness(timestamp, at, maximum)
    if result["status"] == "unknown":
        return result, previous
    # A regressed source clock is evidence of uncertainty, not recovery.
    if previous is not None and timestamp < previous:
        return {"status": "unknown", "reason": "timestamp_regression",
                "age_seconds": result["age_seconds"], "previous_max_timestamp": previous}, previous
    return result, timestamp


def normalize_capture(raw: Any) -> tuple[int, int | None, tuple[tuple[str, int | None], ...]]:
    capture = obj(raw, "capture")
    at = epoch(capture.get("observed_at"), "observed_at")
    feed = obj(capture.get("feed"), "feed")
    header = obj(feed.get("header"), "header")
    if header.get("gtfsRealtimeVersion") != "2.0":
        raise ReplayError("only GTFS Realtime 2.0 is supported")
    if header.get("incrementality", "FULL_DATASET") != "FULL_DATASET":
        raise ReplayError("only FULL_DATASET captures are supported")
    header_ts = optional_epoch(header, "header.timestamp")
    entities = feed.get("entity", [])
    if not isinstance(entities, list) or len(entities) > MAX_ENTITIES:
        raise ReplayError(f"entity must be a list of <= {MAX_ENTITIES} entries")
    vehicles: dict[str, int | None] = {}
    for raw_entity in entities:
        entity = obj(raw_entity, "entity")
        identifier = bounded_id(entity.get("id"))
        if identifier in vehicles:
            raise ReplayError(f"duplicate entity id: {identifier}")
        if entity.get("isDeleted", False) is not False:
            raise ReplayError("deleted entities are unsupported in this full-dataset vehicle replay")
        position = obj(entity.get("vehicle"), "entity.vehicle")
        if any(key in entity for key in ("tripUpdate", "alert", "shape", "stop", "tripModifications")):
            raise ReplayError("mixed entity types are not supported")
        vehicles[identifier] = optional_epoch(position, "vehicle.timestamp")
    return at, header_ts, tuple(sorted(vehicles.items()))


def replay(captures: Any) -> dict[str, Any]:
    if not isinstance(captures, list) or not 1 <= len(captures) <= MAX_SNAPSHOTS:
        raise ReplayError(f"captures must be a list with 1..{MAX_SNAPSHOTS} entries")
    accepted: dict[int, tuple[Any, ...]] = {}
    snapshots: list[dict[str, Any]] = []
    incidents: list[dict[str, Any]] = []
    active: dict[str, dict[str, Any]] = {}
    prior_capture: int | None = None
    stale_flags = 0
    vehicle_high_water: dict[str, int] = {}
    header_high_water: int | None = None
    regressions = 0
    duplicates = 0
    for index, raw in enumerate(captures, 1):
        try:
            at, header_ts, vehicles = normalize_capture(raw)
            # Only the freshness-relevant fields participate in equivalence.
            signature = (header_ts, vehicles)
            if at in accepted:
                if accepted[at] != signature:
                    raise ReplayError("contradictory duplicate capture time")
                duplicates += 1
                continue
            if prior_capture is not None and at <= prior_capture:
                raise ReplayError("capture times must increase")
            accepted[at] = signature
            prior_capture = at
        except ReplayError as exc:
            raise ReplayError(f"capture {index}: {exc}") from exc

        observations = []
        for identifier, timestamp in vehicles:
            baseline = freshness(timestamp, at, VEHICLE_MAX_AGE)
            stale_flags += baseline["status"] == "stale"
            result, high_water = observed_freshness(
                timestamp, at, VEHICLE_MAX_AGE, vehicle_high_water.get(identifier)
            )
            if high_water is not None:
                vehicle_high_water[identifier] = high_water
            regressions += result["reason"] == "timestamp_regression"
            observations.append({"entity_id": identifier, "timestamp": timestamp, **result})
            if result["status"] == "stale":
                if identifier not in active:
                    incident = {
                        "incident_id": f"I{len(incidents) + 1:04d}",
                        "entity_id": identifier,
                        "opened_at": at,
                        "closed_at": None,
                        "last_stale_at": at,
                        "stale_observations": 0,
                        "observed_span_seconds": None,
                    }
                    active[identifier] = incident
                    incidents.append(incident)
                incident = active[identifier]
                incident["last_stale_at"] = at
                incident["stale_observations"] += 1
            elif result["status"] == "fresh" and identifier in active:
                incident = active.pop(identifier)
                incident["closed_at"] = at
                incident["observed_span_seconds"] = at - incident["opened_at"]
        present = {identifier for identifier, _ in vehicles}
        header_result, header_high_water = observed_freshness(
            header_ts, at, HEADER_MAX_AGE, header_high_water
        )
        regressions += header_result["reason"] == "timestamp_regression"
        snapshots.append({
            "observed_at": at,
            "header": {"timestamp": header_ts, **header_result},
            "vehicles": observations,
            "open_incident_entities_not_seen": sorted(active.keys() - present),
        })
    return {
        "schema_version": 2,
        "thresholds_seconds": {"vehicle": VEHICLE_MAX_AGE, "header_operational": HEADER_MAX_AGE},
        "snapshots": snapshots,
        "incidents": incidents,
        "summary": {
            "unique_captures": len(snapshots),
            "duplicate_captures_ignored": duplicates,
            "baseline_stale_vehicle_flags": stale_flags,
            "timestamp_regressions": regressions,
            "incidents_opened": len(incidents),
            "incidents_closed": len(incidents) - len(active),
            "incidents_still_open": len(active),
        },
    }


def read_captures(path: Path) -> Any:
    with path.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ReplayError("capture file too large")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ReplayError(f"invalid capture JSON: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path, nargs="?")
    parser.add_argument("--history", type=Path, help="append to or read a local single-feed history database")
    parser.add_argument("--wire", action="store_true", help="read base64 protobuf capture manifest")
    args = parser.parse_args(argv)
    if args.captures is None and (args.history is None or args.wire):
        parser.error("provide captures, or --history without --wire to read a saved report")
    try:
        captures = read_captures(args.captures) if args.captures is not None else None
        if args.wire:
            from wire_capture import decode_wire_captures

            captures = decode_wire_captures(captures)
        if args.history is not None:
            from history import update_history

            report = update_history(args.history, captures)
        else:
            report = replay(captures)
    except (OSError, ReplayError) as exc:
        print(f"replay failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
