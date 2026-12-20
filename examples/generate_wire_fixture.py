"""Regenerate the authored protobuf manifest from the existing JSON fixture."""
import base64
import json
from pathlib import Path

from google.transit import gtfs_realtime_pb2 as gtfs

HERE = Path(__file__).resolve().parent


def main():
    captures = json.loads((HERE / "synthetic-replay.json").read_text())
    wire = []
    for capture in captures:
        feed = gtfs.FeedMessage()
        original = capture["feed"]
        feed.header.gtfs_realtime_version = original["header"]["gtfsRealtimeVersion"]
        if "timestamp" in original["header"]:
            feed.header.timestamp = int(original["header"]["timestamp"])
        for source in original["entity"]:
            entity = feed.entity.add(id=source["id"])
            entity.vehicle.SetInParent()
            if "timestamp" in source["vehicle"]:
                entity.vehicle.timestamp = int(source["vehicle"]["timestamp"])
        wire.append({"observed_at": capture["observed_at"],
                     "payload_b64": base64.b64encode(feed.SerializeToString(deterministic=True)).decode("ascii")})
    print(json.dumps(wire, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
