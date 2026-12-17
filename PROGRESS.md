# Progress

## 2026-12-17 — synthetic freshness replay
- ImportReview passed its agreed CLI MVP gate first (main e95f08c, CI 50124953034). Selected the TransitFeedWatch candidate after rechecking the research report, GTFS guidance and existing validators/Transitland; see PROBLEM.md.
- Implemented an offline GTFS-Realtime vehicle-position subset replay, incident lifecycle, independent header age, strict timestamp/presence checks and bounded capture inputs. Baseline counts two stale observations; the known answer is one closed incident, 30s observed span, one skipped duplicate. No false recovery on missing/future or absent timestamps.
- Python 3.12.16: ran 18 unittest cases, compileall, CLI output compared byte-for-byte with the recorded report, workflow YAML parsed. No local lint tool or container runtime observed; no binary decoder, live feed or pilot. Added two-version CI, pending remote verification.
- Next: publish as a reviewable branch, verify CI; then narrow real protobuf decoding and synthetic malformed-wire tests, with feed rights separately verified before live ingestion. No user access or local demand established.
