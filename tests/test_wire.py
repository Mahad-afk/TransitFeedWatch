import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from capture_contract import ReplayError
from transitfeedwatch import replay
from wire_capture import MAX_WIRE_BYTES, decode_wire_captures

ROOT = Path(__file__).resolve().parents[1]
AT = 1797519600

try:
    from google.transit import gtfs_realtime_pb2 as gtfs
except ImportError:
    gtfs = None


def base_feed():
    feed = gtfs.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = AT - 5
    return feed


def capture(payload):
    return {"observed_at": AT, "payload_b64": base64.b64encode(payload).decode("ascii")}


def encoded(feed):
    return capture(feed.SerializeToString())


@unittest.skipIf(gtfs is None, "install requirements-wire.txt to exercise wire mode")
class WireTests(unittest.TestCase):
    def test_binary_replay_exactly_matches_json(self):
        wire = json.loads((ROOT / "examples/synthetic-wire.json").read_text())
        source = json.loads((ROOT / "examples/synthetic-replay.json").read_text())
        self.assertEqual(replay(decode_wire_captures(wire)), replay(source))

    def test_timestamp_presence_and_unknown(self):
        feed = base_feed()
        feed.header.ClearField("timestamp")
        entity = feed.entity.add(id="A")
        entity.vehicle.SetInParent()
        report = replay(decode_wire_captures([encoded(feed)]))
        self.assertEqual(report["snapshots"][0]["header"]["status"], "unknown")
        self.assertEqual(report["snapshots"][0]["vehicles"][0]["reason"], "missing_timestamp")

    def test_explicit_zero_is_not_missing(self):
        feed = base_feed()
        feed.entity.add(id="A").vehicle.timestamp = 0
        with self.assertRaisesRegex(ReplayError, "positive Unix timestamp"):
            replay(decode_wire_captures([encoded(feed)]))

    def test_empty_and_uninitialized_message(self):
        for payload in [b"", gtfs.FeedMessage().SerializePartialToString()]:
            with self.subTest(payload=payload), self.assertRaisesRegex(ReplayError, "required"):
                decode_wire_captures([capture(payload)])
        feed = base_feed()
        feed.entity.add().vehicle.SetInParent()
        with self.assertRaisesRegex(ReplayError, "required"):
            decode_wire_captures([capture(feed.SerializePartialToString())])

    def test_truncated_binary_is_not_an_incident(self):
        feed = base_feed()
        feed.entity.add(id="A").vehicle.timestamp = AT - 100
        with self.assertRaisesRegex(ReplayError, "malformed"):
            decode_wire_captures([capture(feed.SerializeToString()[:-1])])

    def test_invalid_base64_and_bounds(self):
        for invalid in ["not!base64", "á", "a" * (4 * ((MAX_WIRE_BYTES + 2) // 3) + 1)]:
            with self.subTest(value=invalid[:10]), self.assertRaises(ReplayError):
                decode_wire_captures([{"observed_at": AT, "payload_b64": invalid}])
        with self.assertRaisesRegex(ReplayError, "too large"):
            decode_wire_captures([capture(b"x" * (MAX_WIRE_BYTES + 1))])

    def test_differential_feed_refused(self):
        feed = base_feed()
        feed.header.incrementality = gtfs.FeedHeader.DIFFERENTIAL
        with self.assertRaisesRegex(ReplayError, "FULL_DATASET"):
            decode_wire_captures([encoded(feed)])

    def test_mixed_entity_refused(self):
        feed = base_feed()
        entity = feed.entity.add(id="X")
        entity.vehicle.SetInParent()
        entity.alert.SetInParent()
        with self.assertRaisesRegex(ReplayError, "mixed"):
            decode_wire_captures([encoded(feed)])

    def test_deleted_or_nonvehicle_refused(self):
        feed = base_feed()
        feed.entity.add(id="A").alert.SetInParent()
        with self.assertRaisesRegex(ReplayError, "vehicle"):
            decode_wire_captures([encoded(feed)])
        feed = base_feed()
        entity = feed.entity.add(id="A", is_deleted=True)
        entity.vehicle.SetInParent()
        with self.assertRaisesRegex(ReplayError, "deleted"):
            replay(decode_wire_captures([encoded(feed)]))

    def test_duplicate_entity_refused(self):
        feed = base_feed()
        for _ in range(2):
            feed.entity.add(id="A").vehicle.SetInParent()
        with self.assertRaisesRegex(ReplayError, "duplicate entity"):
            replay(decode_wire_captures([encoded(feed)]))

    def test_bad_manifest_cli_has_no_traceback_or_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "bad.json"
            bad.write_text(json.dumps([capture(b"\xff")]))
            proc = subprocess.run([sys.executable, str(ROOT / "transitfeedwatch.py"), "--wire", str(bad)],
                                  capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stdout, b"")
            self.assertIn(b"malformed", proc.stderr)
            self.assertNotIn(b"Traceback", proc.stderr)

    def test_generated_fixture_and_cli_reproducible(self):
        fixture = subprocess.check_output([sys.executable, str(ROOT / "examples/generate_wire_fixture.py")])
        self.assertEqual(fixture, (ROOT / "examples/synthetic-wire.json").read_bytes())
        report = subprocess.check_output([sys.executable, str(ROOT / "transitfeedwatch.py"),
                                          "--wire", str(ROOT / "examples/synthetic-wire.json")])
        self.assertEqual(report, (ROOT / "examples/replay-report.json").read_bytes())
