"""Decode bounded, local GTFS-Realtime FeedMessage captures.

Use upstream generated bindings, not a hand-written protobuf parser.
Only freshness-relevant fields are projected into the existing replay contract.
"""
from __future__ import annotations

import base64
import binascii
from typing import Any

from capture_contract import MAX_ENTITIES, MAX_SNAPSHOTS, ReplayError, obj

MAX_WIRE_BYTES = 512 * 1024
MAX_BASE64_CHARS = 4 * ((MAX_WIRE_BYTES + 2) // 3)


def decode_wire_capture(raw: Any) -> dict[str, Any]:
    # Lazy import keeps the existing JSON-only CLI usable without dependencies.
    try:
        from google.protobuf.message import DecodeError
        from google.transit import gtfs_realtime_pb2 as gtfs
    except ImportError as exc:
        raise ReplayError("wire mode requires: python -m pip install -r requirements-wire.txt") from exc

    capture = obj(raw, "wire capture")
    if set(capture) != {"observed_at", "payload_b64"}:
        raise ReplayError("wire capture requires exactly observed_at and payload_b64")
    encoded = capture["payload_b64"]
    if not isinstance(encoded, str) or len(encoded) > MAX_BASE64_CHARS:
        raise ReplayError("wire payload must be bounded base64 text")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ReplayError("invalid base64 wire payload") from exc
    if len(payload) > MAX_WIRE_BYTES:
        raise ReplayError("wire payload too large")
    message = gtfs.FeedMessage()
    try:
        message.ParseFromString(payload)
    except DecodeError as exc:
        raise ReplayError("malformed GTFS-Realtime protobuf") from exc
    if not message.IsInitialized():
        raise ReplayError("missing required GTFS-Realtime protobuf fields")
    if len(message.entity) > MAX_ENTITIES:
        raise ReplayError(f"entity must be a list of <= {MAX_ENTITIES} entries")

    header = {"gtfsRealtimeVersion": message.header.gtfs_realtime_version}
    if message.header.incrementality != gtfs.FeedHeader.FULL_DATASET:
        raise ReplayError("only FULL_DATASET captures are supported")
    if message.header.HasField("timestamp"):
        header["timestamp"] = message.header.timestamp

    entities = []
    for entity in message.entity:
        if not entity.HasField("vehicle"):
            raise ReplayError("only vehicle entities are supported")
        if any(field.name not in {"id", "vehicle", "is_deleted"} for field, _ in entity.ListFields()):
            raise ReplayError("mixed entity types are not supported")
        projected: dict[str, Any] = {"id": entity.id, "vehicle": {}}
        if entity.HasField("is_deleted"):
            projected["isDeleted"] = entity.is_deleted
        if entity.vehicle.HasField("timestamp"):
            projected["vehicle"]["timestamp"] = entity.vehicle.timestamp
        entities.append(projected)
    return {"observed_at": capture["observed_at"], "feed": {"header": header, "entity": entities}}


def decode_wire_captures(captures: Any) -> list[dict[str, Any]]:
    if not isinstance(captures, list) or not 1 <= len(captures) <= MAX_SNAPSHOTS:
        raise ReplayError(f"captures must be a list with 1..{MAX_SNAPSHOTS} entries")
    decoded = []
    for index, raw in enumerate(captures, 1):
        try:
            decoded.append(decode_wire_capture(raw))
        except ReplayError as exc:
            raise ReplayError(f"wire capture {index}: {exc}") from exc
    return decoded
