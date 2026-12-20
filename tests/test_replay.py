import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from transitfeedwatch import MAX_BYTES, ReplayError, freshness, read_captures, replay

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'examples' / 'synthetic-replay.json'
AT = 1797519600


def load():
    return json.loads(FIXTURE.read_text())


def capture(at, vehicles, header_age=5):
    return {'observed_at': at, 'feed': {'header': {'gtfsRealtimeVersion': '2.0', 'timestamp': str(at-header_age)},
        'entity': [{'id': key, 'vehicle': {} if ts is None else {'timestamp': ts}}
                   for key, ts in vehicles.items()]}}


class ReplayTests(unittest.TestCase):
    def test_known_answer_and_recovery(self):
        report = replay(load())
        first = report['snapshots'][0]
        self.assertEqual(first['observed_at'], AT)
        self.assertEqual(first['header']['age_seconds'], 5)
        self.assertEqual(first['header']['status'], 'fresh')
        self.assertEqual([(v['entity_id'], v['age_seconds'], v['status']) for v in first['vehicles']],
                         [('A', 100, 'stale'), ('B', 10, 'fresh'), ('C', None, 'unknown')])
        self.assertEqual(report['incidents'], [{'incident_id': 'I0001', 'entity_id': 'A', 'opened_at': AT,
            'closed_at': AT+30, 'last_stale_at': AT+15, 'stale_observations': 2, 'observed_span_seconds': 30}])
        self.assertEqual(report['summary'], {'unique_captures': 3, 'duplicate_captures_ignored': 1,
            'baseline_stale_vehicle_flags': 2, 'timestamp_regressions': 0, 'incidents_opened': 1, 'incidents_closed': 1, 'incidents_still_open': 0})

    def test_repeat_replay_byte_stable(self):
        self.assertEqual(json.dumps(replay(load()), sort_keys=True), json.dumps(replay(load()), sort_keys=True))

    def test_older_duplicate_and_entity_order_no_incident_changes(self):
        data = load()
        original = replay(data)
        duplicate = copy.deepcopy(data[0]); duplicate['feed']['entity'].reverse()
        changed = replay(data + [duplicate])
        self.assertEqual(changed['incidents'], original['incidents'])
        self.assertEqual(changed['snapshots'], original['snapshots'])
        self.assertEqual(changed['summary']['duplicate_captures_ignored'], 2)

    def test_same_feed_later_is_not_duplicate(self):
        a = capture(AT, {'A': AT-90})
        b = copy.deepcopy(a); b['observed_at'] += 1
        r = replay([a,b]); self.assertEqual(r['summary']['unique_captures'], 2)
        self.assertEqual(r['incidents'][0]['opened_at'], AT+1)

    def test_unknown_and_absence_do_not_close_incident(self):
        r = replay([capture(AT, {'A': AT-100}), capture(AT+10, {'A': None}),
                    capture(AT+20, {}), capture(AT+30, {'A': AT+31})])
        self.assertEqual(r['summary']['incidents_still_open'], 1)
        self.assertIsNone(r['incidents'][0]['closed_at'])
        self.assertEqual(r['snapshots'][2]['open_incident_entities_not_seen'], ['A'])
        self.assertEqual(r['snapshots'][3]['vehicles'][0]['reason'], 'future_timestamp')

    def test_reopen_after_observed_recovery(self):
        r = replay([capture(AT, {'A': AT-100}), capture(AT+1, {'A': AT}), capture(AT+100, {'A': AT})])
        self.assertEqual([i['incident_id'] for i in r['incidents']], ['I0001','I0002'])
        self.assertEqual(r['summary']['incidents_still_open'], 1)

    def test_exact_thresholds(self):
        self.assertEqual(freshness(AT-90, AT, 90)['status'], 'fresh')
        self.assertEqual(freshness(AT-91, AT, 90)['status'], 'stale')
        self.assertEqual(freshness(AT, AT, 90)['status'], 'fresh')
        self.assertEqual(freshness(AT+1, AT, 90)['status'], 'unknown')
        self.assertEqual(freshness(None, AT, 90)['status'], 'unknown')

    def test_header_independent_from_vehicle(self):
        r = replay([capture(AT, {'A': AT-10}, header_age=31)])
        self.assertEqual(r['snapshots'][0]['header']['status'], 'stale')
        self.assertEqual(r['snapshots'][0]['vehicles'][0]['status'], 'fresh')
        data = capture(AT, {'A': None}); del data['feed']['header']['timestamp']
        self.assertEqual(replay([data])['snapshots'][0]['header']['status'], 'unknown')

    def test_conflicting_same_time_refused(self):
        with self.assertRaisesRegex(ReplayError, 'contradictory duplicate'):
            replay([capture(AT, {'A': AT-100}), capture(AT, {'A': AT})])

    def test_out_of_order_refused(self):
        with self.assertRaisesRegex(ReplayError, 'increase'):
            replay([capture(AT+1, {}), capture(AT, {})])

    def test_duplicate_entity_refused(self):
        data = capture(AT, {'A': AT}); data['feed']['entity'].append(data['feed']['entity'][0])
        with self.assertRaisesRegex(ReplayError, 'duplicate entity'):
            replay([data])

    def test_invalid_timestamps_refused(self):
        for ts in [True, -1, 0, 1.5, 'x', '9999999999999', '١٢٣', 253402300800]:
            with self.subTest(ts=ts), self.assertRaises(ReplayError):
                replay([capture(AT, {'A': ts})])
        data = capture(AT, {}); data['feed']['header']['timestamp'] = None
        with self.assertRaises(ReplayError): replay([data])

    def test_differential_or_nonvehicle_refused(self):
        diff = capture(AT, {}); diff['feed']['header']['incrementality'] = 'DIFFERENTIAL'
        with self.assertRaisesRegex(ReplayError, 'FULL_DATASET'): replay([diff])
        alert = capture(AT, {}); alert['feed']['entity'] = [{'id': 'A', 'alert': {}}]
        with self.assertRaisesRegex(ReplayError, 'vehicle'): replay([alert])

    def test_missing_entities_and_no_recovery_signal(self):
        a = capture(AT, {'A': AT-100}); b = capture(AT+1, {}); del b['feed']['entity']
        self.assertEqual(replay([a,b])['summary']['incidents_still_open'], 1)

    def test_bounds(self):
        for data in [[], {}, [capture(AT,{})]*1001, [capture(AT,{str(i): AT for i in range(2001)})]]:
            with self.subTest(kind=type(data)), self.assertRaises(ReplayError): replay(data)
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'large.json'; p.write_bytes(b'x'*(MAX_BYTES+1))
            with self.assertRaisesRegex(ReplayError, 'large'): read_captures(p)

    def test_json_malformed_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'bad.json'
            for invalid in (b'\xff', b'{', b'{"a":1,"a":2}', b'[NaN]'):
                p.write_bytes(invalid)
                with self.subTest(invalid=invalid), self.assertRaises(ReplayError): read_captures(p)

    def test_cli_output_matches_checked_fixture(self):
        r = subprocess.run([sys.executable, str(ROOT/'transitfeedwatch.py'), str(FIXTURE)], capture_output=True, check=True)
        self.assertEqual(r.stdout, (ROOT/'examples'/'replay-report.json').read_bytes())
        self.assertEqual(r.stderr, b'')

    def test_cli_failure_does_not_emit_partial_report(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'bad.json'
            p.write_text(json.dumps([capture(AT, {'A': AT-100}), capture(AT-1,{})]))
            r = subprocess.run([sys.executable, str(ROOT/'transitfeedwatch.py'), str(p)], capture_output=True)
            self.assertEqual(r.returncode, 1)
            self.assertEqual(r.stdout, b'')
            self.assertIn(b'capture 2', r.stderr)


if __name__ == '__main__': unittest.main()
