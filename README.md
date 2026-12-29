# TransitFeedWatch

Offline freshness incident replay for a transit application maintainer. A feed can have a recent header while individual vehicle positions are stale. This research prototype turns a bounded sequence of vehicle-position captures into a deterministic JSON report of observations and recovery evidence.

## Try it

Python 3.10+; JSON-only replay needs no third-party packages or network access. Install the pinned wire dependencies for the complete test suite. From this directory:

```sh
python -m pip install -r requirements-wire.txt
python -m unittest discover -s tests -v
python transitfeedwatch.py examples/synthetic-replay.json > report.json
```

Compare `report.json` with `examples/replay-report.json`. This known-answer fixture starts at 15:00:00 UTC on 2026-12-17. At the first capture the header is 5s old, A is 100s old (stale), B is 10s old (fresh), and C has no timestamp (unknown). A is stale a second time and then fresh at 15:00:30. There is one repeated capture. The independent-snapshot baseline has two stale flags; the replay has one incident, recovered after a 30-second *observed span*. The duplicate adds no incident. This is an authored synthetic fixture, not performance or adoption evidence.

## Capture contract

The input is a UTF-8 JSON array, each element `{"observed_at": 1797519600, "feed": {"header": {"gtfsRealtimeVersion": "2.0", "timestamp": "1797519595"}, "entity": [{"id": "A", "vehicle": {"timestamp": "1797519500"}}]}}`. The nested feed is a subset of protobuf JSON's lower-camel-case representation, limited to GTFS Realtime 2.0 full-dataset vehicle positions. Capture and present timestamps are positive Unix seconds as integers or decimal strings, never local-time strings. Omit a timestamp to represent unknown; explicit null/zero, malformed data and mixed/deleted/differential entity types are rejected rather than guessed. `FeedEntity.id` must identify the same entity across captures. A feed-specific mapping from vehicle IDs may be necessary in practice. This is not a full conformance validator.

- Input: at most 2 MiB, 1–1000 captures, and 2000 entities per capture. New capture times must be strictly increasing. Same-time duplicates with equivalent freshness-relevant fields are ignored (order of entities does not matter); differing header or vehicle timestamps at that time are rejected. Unrelated fields are not compared, so these are not full protobuf byte checksums.
- Vehicle age over 90 seconds is stale; exactly 90 is fresh. Header age over 30 seconds is a separate operational heuristic chosen for this tool, not a conformance rule. Missing or future timestamps are unknown; header time never substitutes for vehicle time. Absence is not a cancellation, and unknown/absent observations cannot close an open incident. A later fresh, non-regressed observation closes it; a subsequent stale observation starts a new incident. Observed spans use stored capture times, not wall clock; they are not exact incident onset/end or SLA measurements.
- The receipt lists every accepted capture, vehicle timestamp/status and all incidents, including unresolved ones. The baseline counts stale observations across unique captures independently. Repeat observations of an unchanged feed at a later capture time are real observations (age may increase). Identical replays serialize identically. Malformed input, contradictory same-time observations, or out-of-order input exit 1 with no partial JSON on stdout. Batch replay remains available without persistence. There is no live polling, retention service, static-route mapping, or alert delivery.

See [problem brief](PROBLEM.md) for research, existing alternatives, test criteria, input rights and the user-access gap. Keep real captures private unless their specific license and consent permit distribution. No website scraping or actual feed polling is performed.

## Binary protobuf capture replay

The optional binary path uses the [official Python bindings](https://gtfs.org/documentation/realtime/language-bindings/python/) and the same freshness/incident engine as JSON replay. The input is a JSON array of records with exactly `observed_at` (capture Unix seconds) and `payload_b64` (base64 of one serialized GTFS-Realtime FeedMessage). It accepts only the documented full-dataset 2.0 vehicle-position subset. The capture manifest remains bounded to 2 MiB; each decoded message is bounded to 512 KiB. Malformed encoding, truncated messages, missing protobuf-required fields, incompatible entity types known to the pinned schema and explicit zero timestamps fail closed with no partial output. Optional timestamp presence is checked with `HasField`, so an omitted timestamp stays unknown. Unknown protobuf extensions are outside this freshness projection and are not validated.

```sh
python -m pip install -r requirements-wire.txt
python examples/generate_wire_fixture.py > /tmp/wire.json
python transitfeedwatch.py --wire examples/synthetic-wire.json > /tmp/wire-report.json
diff -u examples/replay-report.json /tmp/wire-report.json
```

The synthetic binary fixture is generated from the original known-answer JSON fixture; both paths produce the identical report. The tool does not make network requests and does not declare a feed compliant or a service cancelled.

## Persistent history and timestamp regressions

Report schema 2 adds an independent timestamp regression check for the header and each entity. A timestamp earlier than its previous highest non-future value is reported as unknown with reason `timestamp_regression`, observed age and previous maximum. It cannot open or close an incident. Missing, future and absent observations do not reset that high-water mark; an unchanged timestamp is not a regression, and its age can still become stale. The simple baseline still counts independently stale ages, even if a regression makes them uncertain. Stable feed entity IDs are required; use a separate history when the source or ID semantics change.

Append captures to a local SQLite journal or regenerate its report in a fresh process:

```sh
python transitfeedwatch.py --history history.db examples/synthetic-replay.json > history-report.json
python transitfeedwatch.py --history history.db --wire examples/synthetic-wire.json > repeated-report.json
diff -u history-report.json repeated-report.json
python transitfeedwatch.py --history history.db > restarted-report.json
diff -u history-report.json restarted-report.json
```

The database stores only canonical freshness fields, not raw protobuf messages. It keeps at most 1,000 unique captures and 2 MiB of canonical payloads (SQLite overhead is extra), with no automatic eviction. Each batch is checked against stored observations in one transaction: identical captures do not write again, new times must increase, conflicting or malformed batches do not change an existing history. The durable report is over the deduplicated journal, so its duplicate count is zero; it does not track import attempts. Use plain replay for per-manifest duplicate counts. If full, retain/export the old report and choose a new database consciously; incident IDs and high-water state reset in the new journal.

Use a trusted local path and a single feed per database. Newly created history files have owner-only permissions on POSIX; keep the parent directory private, including transient SQLite files. Do not open arbitrary third-party SQLite files. Stop writers before copying the database for backup, and restore by copying to a separate path and regenerating the report with `--history`; never replace a running database. If initial creation is interrupted and the file is not recognized, preserve it for inspection and choose a new file. No automated retention, authentication or encryption is provided. Delete private captures and journals according to your retention policy.

## Container and delivery

```sh
docker build -t transitfeedwatch:local .
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges \
  --mount "type=bind,source=$PWD/examples,target=/fixtures,readonly" \
  transitfeedwatch:local --wire /fixtures/synthetic-wire.json
bash scripts/smoke_container.sh transitfeedwatch:local
```

The CLI requires no network or listening port, so it does not need a reverse proxy or HTTP health endpoint. The multi-stage image defaults to UID 10001 and a read-only runtime with network disabled. The smoke script additionally tests a writable isolated history mount with the non-root host UID; run it as a normal user. Dependencies and CI action refs are pinned; the Python base tag is mutable, so rebuilds are not guaranteed byte-identical. CI builds, smoke-tests and scans the image for critical vulnerabilities. A fresh runner downloads the same archive, verifies its checksum and Docker image ID, loads it and exercises replay and SQLite recovery again. Main artifacts are retained for 14 days and branch artifacts for one day. Download the trusted Actions artifact for your chosen commit, extract it into `image-export/`, and run the following from that revision as a non-root user with Docker access.

```sh
bash scripts/recover_image.sh image-export "$(git rev-parse HEAD)"
```

GHCR denied the December 20 publication attempt. When registry write access is available, run the checks workflow manually on main with `publish=true` to upload the exact tested image under its commit-SHA tag. Package publication remains outstanding until the registry accepts the push.

## Validation and next milestone

Initial replay and binary adapter passed main CI: [December 17](https://github.com/Mahad-afk/TransitFeedWatch/actions/runs/50125903706) and [December 20](https://github.com/Mahad-afk/TransitFeedWatch/actions/runs/50635812631). The history/regression slice has 48 local passing tests on Python 3.12.16, Ruff F/E9, CLI fixture parity, compileall and shell syntax checks. Docker is unavailable in the local editing environment; container, scanner and publishing checks must be verified in Actions before claiming them. Synthetic fixture evidence does not demonstrate adoption, real feed accuracy or SLA performance. Next: complete the delivery gate; seek authorized feed captures and a consenting maintainer before live polling.
