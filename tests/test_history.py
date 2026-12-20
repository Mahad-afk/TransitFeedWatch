import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from capture_contract import ReplayError
from history import update_history
from test_replay import AT, ROOT, capture, load
from transitfeedwatch import replay


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "history.db"

    def report(self):
        return update_history(self.path)

    def test_split_batches_same_as_unique_replay_and_restart(self):
        data = load()
        first = update_history(self.path, data[:2])
        self.assertEqual(first["summary"]["incidents_still_open"], 1)
        last = update_history(self.path, data[2:])
        self.assertEqual(last, replay([data[0], data[1], data[3]]))
        self.assertEqual(last, self.report())
        self.assertEqual(last["incidents"][0]["observed_span_seconds"], 30)
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_duplicate_batch_has_zero_business_writes_and_same_report(self):
        data = load()
        initial = update_history(self.path, data)
        before = self.path.read_bytes()
        self.assertEqual(update_history(self.path, data), initial)
        self.assertEqual(self.path.read_bytes(), before)

    def test_conflict_after_new_capture_rolls_back_whole_batch(self):
        initial = update_history(self.path, [capture(AT, {"A": AT-100})])
        with self.assertRaisesRegex(ReplayError, "contradictory"):
            update_history(self.path, [capture(AT+10, {"A": AT}),
                                       capture(AT, {"A": AT})])
        self.assertEqual(self.report(), initial)

    def test_older_new_capture_is_rejected(self):
        initial = update_history(self.path, [capture(AT+10, {})])
        with self.assertRaisesRegex(ReplayError, "increase"):
            update_history(self.path, [capture(AT, {})])
        self.assertEqual(self.report(), initial)

    def test_invalid_initial_input_does_not_create_file(self):
        with self.assertRaises(ReplayError):
            update_history(self.path, [capture(AT, {"A": 0})])
        self.assertFalse(self.path.exists())

    def test_missing_history_read_does_not_create_file(self):
        with self.assertRaises(ReplayError):
            self.report()
        self.assertFalse(self.path.exists())

    def test_unrelated_database_is_refused_without_modification(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE important (value TEXT)")
            db.execute("INSERT INTO important VALUES ('keep')")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ReplayError, "not a supported"):
            update_history(self.path, [capture(AT, {})])
        self.assertEqual(self.path.read_bytes(), before)

    def test_history_bound_is_atomic(self):
        initial = update_history(self.path, [capture(AT, {})])
        with patch("history.MAX_SNAPSHOTS", 2):
            with self.assertRaisesRegex(ReplayError, "history full"):
                update_history(self.path, [capture(AT+1, {}), capture(AT+2, {})])
        self.assertEqual(self.report(), initial)

    def test_history_byte_limit_is_atomic(self):
        initial = update_history(self.path, [capture(AT, {})])
        with patch("history.MAX_HISTORY_BYTES", 300):
            with self.assertRaisesRegex(ReplayError, "history full"):
                update_history(self.path, [capture(AT+1, {"A"*128: AT, "B"*128: AT})])
        self.assertEqual(self.report(), initial)

    def test_corrupt_record_rejected(self):
        update_history(self.path, [capture(AT, {})])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE captures SET payload = '{}'")
        with self.assertRaisesRegex(ReplayError, "invalid stored history"):
            self.report()

    def test_incompatible_schema_version_rejected(self):
        update_history(self.path, [capture(AT, {})])
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(ReplayError, "not a supported"):
            self.report()

    def test_cli_append_read_and_wire_duplicate(self):
        cli = [sys.executable, str(ROOT / "transitfeedwatch.py"), "--history", str(self.path)]
        report = subprocess.check_output(cli + [str(ROOT / "examples/synthetic-replay.json")])
        self.assertEqual(subprocess.check_output(cli), report)
        self.assertEqual(subprocess.check_output(cli + ["--wire", str(ROOT / "examples/synthetic-wire.json")]), report)
        self.assertEqual(json.loads(report)["summary"]["unique_captures"], 3)

    def test_cli_conflict_has_no_partial_output(self):
        update_history(self.path, [capture(AT, {})])
        bad = Path(self.temp.name) / "bad.json"
        bad.write_text(json.dumps([capture(AT, {"A": AT})]))
        result = subprocess.run([sys.executable, str(ROOT / "transitfeedwatch.py"),
                                 "--history", str(self.path), str(bad)], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"contradictory", result.stderr)
        self.assertEqual(self.report()["summary"]["unique_captures"], 1)


class RegressionTests(unittest.TestCase):
    def test_regressed_vehicle_clock_does_not_open_spurious_incident(self):
        report = replay([capture(AT, {"A": AT-10}), capture(AT+10, {"A": AT-100})])
        observed = report["snapshots"][1]["vehicles"][0]
        self.assertEqual(observed["status"], "unknown")
        self.assertEqual(observed["reason"], "timestamp_regression")
        self.assertEqual(observed["previous_max_timestamp"], AT-10)
        self.assertEqual(observed["age_seconds"], 110)
        self.assertEqual(report["summary"]["baseline_stale_vehicle_flags"], 1)
        self.assertEqual(report["summary"]["incidents_opened"], 0)

    def test_open_incident_survives_regression_then_closes(self):
        report = replay([capture(AT, {"A": AT-100}), capture(AT+10, {"A": AT-110}),
                         capture(AT+20, {}), capture(AT+30, {"A": AT+20})])
        self.assertEqual(report["summary"]["timestamp_regressions"], 1)
        self.assertEqual(report["incidents"][0]["stale_observations"], 1)
        self.assertEqual(report["incidents"][0]["closed_at"], AT+30)

    def test_future_and_missing_do_not_poison_high_water(self):
        report = replay([capture(AT, {"A": AT+999}), capture(AT+10, {"A": None}),
                         capture(AT+20, {"A": AT+15}), capture(AT+30, {"A": AT+14})])
        self.assertEqual(report["snapshots"][2]["vehicles"][0]["status"], "fresh")
        self.assertEqual(report["snapshots"][3]["vehicles"][0]["reason"], "timestamp_regression")

    def test_header_regression_independent_of_vehicle(self):
        report = replay([capture(AT, {"A": AT-5}), capture(AT+10, {"A": AT+5}, header_age=20)])
        self.assertEqual(report["snapshots"][1]["header"]["reason"], "timestamp_regression")
        self.assertEqual(report["snapshots"][1]["vehicles"][0]["status"], "fresh")

    def test_high_water_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            update_history(path, [capture(AT, {"A": AT-10})])
            report = update_history(path, [capture(AT+10, {"A": AT-100})])
            self.assertEqual(report["summary"]["timestamp_regressions"], 1)


if __name__ == "__main__":
    unittest.main()
