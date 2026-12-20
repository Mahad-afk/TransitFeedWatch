# Progress

## 2026-12-17 — synthetic freshness replay
- ImportReview passed its agreed CLI MVP gate first (main e95f08c, CI 50124953034). Selected the TransitFeedWatch candidate after rechecking the research report, GTFS guidance and existing validators/Transitland; see PROBLEM.md.
- Implemented an offline GTFS-Realtime vehicle-position subset replay, incident lifecycle, independent header age, strict timestamp/presence checks and bounded capture inputs. Baseline counts two stale observations; the known answer is one closed incident, 30s observed span, one skipped duplicate. No false recovery on missing/future or absent timestamps.
- Python 3.12.16: ran 18 unittest cases, compileall, CLI output compared byte-for-byte with the recorded report, workflow YAML parsed. No local lint tool or container runtime observed; no binary decoder, live feed or pilot. Added two-version CI, pending remote verification.
- Next: publish as a reviewable branch, verify CI; then narrow real protobuf decoding and synthetic malformed-wire tests, with feed rights separately verified before live ingestion. No user access or local demand established.

## 2026-12-20 — offline binary capture ingestion
- Rechecked main 659b8a9 and passing main CI 50125903706; no open issues or PRs.
- Added an upstream-binding protobuf adapter with bounded manifest/base64/wire size, required-field and optional timestamp presence checks, and consistent error handling with JSON replay. The checked synthetic binary fixture is generated from the existing JSON input.
- Acceptance: both encodings produce an identical report; malformed/truncated or incomplete messages fail without a partial report; missing vehicle timestamps remain unknown; duplicate/differential/deleted/mixed known entity cases retain the existing safety rules.
- Local Python 3.12.16 with gtfs-realtime-bindings 2.0.0 / protobuf 6.33.5: 30 tests passed, including 12 actual binary cases; compilation and deterministic fixture/report comparisons passed. Remote CI pending. No live feed, container, real-user trial or full conformance validation.
- Next: verify PR and main CI, add timestamp-regression evidence and bounded persistence without polling a feed before its rights are established.
