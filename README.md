# TransitFeedWatch

Offline freshness incident replay for a transit application maintainer. A feed can have a recent header while individual vehicle positions are stale. This research prototype turns a bounded sequence of vehicle-position captures into a deterministic JSON report of observations and recovery evidence.

## Try it

Python 3.10+; no third-party packages or network access required. From this directory:

```sh
python -m unittest discover -s tests -v
python transitfeedwatch.py examples/synthetic-replay.json > report.json
```

Compare `report.json` with `examples/replay-report.json`. This known-answer fixture starts at 15:00:00 UTC on 2026-12-17. At the first capture the header is 5s old, A is 100s old (stale), B is 10s old (fresh), and C has no timestamp (unknown). A is stale a second time and then fresh at 15:00:30. There is one repeated capture. The independent-snapshot baseline has two stale flags; the replay has one incident, recovered after a 30-second *observed span*. The duplicate adds no incident. This is an authored synthetic fixture, not performance or adoption evidence.

## Capture contract

The input is a UTF-8 JSON array, each element `{"observed_at": 1797519600, "feed": {"header": {"gtfsRealtimeVersion": "2.0", "timestamp": "1797519595"}, "entity": [{"id": "A", "vehicle": {"timestamp": "1797519500"}}]}}`. The nested feed is a subset of protobuf JSON's lower-camel-case representation, limited to GTFS Realtime 2.0 full-dataset vehicle positions. Capture and present timestamps are positive Unix seconds as integers or decimal strings, never local-time strings. Omit a timestamp to represent unknown; explicit null/zero, malformed data and mixed/deleted/differential entity types are rejected rather than guessed. `FeedEntity.id` must identify the same entity across captures. A feed-specific mapping from vehicle IDs may be necessary in practice. This is not a full wire-format parser or conformance validator.

- Input: at most 2 MiB, 1–1000 captures, and 2000 entities per capture. New capture times must be strictly increasing. Same-time duplicates with equivalent freshness-relevant fields are ignored (order of entities does not matter); differing header or vehicle timestamps at that time are rejected. Unrelated fields are not compared, so these are not full protobuf byte checksums.
- Vehicle age over 90 seconds is stale; exactly 90 is fresh. Header age over 30 seconds is a separate operational heuristic chosen for this tool, not a conformance rule. Missing or future timestamps are unknown; header time never substitutes for vehicle time. Absence is not a cancellation, and unknown/absent observations cannot close an open incident. A later fresh observation closes it; a subsequent stale observation starts a new incident. Observed spans use stored capture times, not wall clock; they are not exact incident onset/end or SLA measurements.
- The receipt lists every accepted capture, vehicle timestamp/status and all incidents, including unresolved ones. The baseline counts stale observations across unique captures independently. Repeat observations of an unchanged feed at a later capture time are real observations (age may increase). Identical replays serialize identically. Malformed input, contradictory same-time observations, or out-of-order input exit 1 with no partial JSON on stdout. This first slice is batch-only; there is no live state, polling, retention service, static-route mapping, or alert delivery.

See [problem brief](PROBLEM.md) for research, existing alternatives, test criteria, input rights and the user-access gap. Keep real captures private unless their specific license and consent permit distribution. No website scraping or actual feed polling is performed.

## Validation and next milestone

18 local tests passed on Python 3.12.16, including no false closure for absent or unknown timestamps, conflicting capture rejection, CLI exit behavior, byte-identical replay, threshold edge cases and input bounds. Compilation, fixture comparison and workflow YAML parsing also passed. CI tests two Python versions and compares the full output. This is not a deployed or piloted product. Next: verify remote CI, then official protobuf decoding (pinned binding dependency), malformed-wire fixtures and timestamp regression evidence; add bounded storage and an authorized polling path only after the offline ingestion is verified and source terms allow it.
