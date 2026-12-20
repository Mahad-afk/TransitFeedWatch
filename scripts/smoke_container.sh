#!/usr/bin/env bash
set -euo pipefail
image="${1:?pass the already built image tag}"
cd "$(dirname "$0")/.."
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
# Use a disposable bind mount, owned by the runner; run with matching non-root
# UID/GID for history writes. Separately verify the image's default UID.
uid="$(docker run --rm --network none --read-only --entrypoint id "$image" -u)"
test "$uid" = 10001
echo "Default runtime UID: $uid"
opts=(--rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges
      --mount "type=bind,source=$PWD/examples,target=/fixtures,readonly")
docker run "${opts[@]}" "$image" /fixtures/synthetic-replay.json > "$temp/json"
diff -u examples/replay-report.json "$temp/json"
docker run "${opts[@]}" "$image" --wire /fixtures/synthetic-wire.json > "$temp/wire"
diff -u "$temp/json" "$temp/wire"
writer=(--user "$(id -u):$(id -g)" --mount "type=bind,source=$temp,target=/history")
test "$(id -u)" != 0
docker run "${opts[@]}" "${writer[@]}" "$image" --history /history/replay.db /fixtures/synthetic-replay.json > "$temp/first"
docker run "${opts[@]}" "${writer[@]}" "$image" --history /history/replay.db --wire /fixtures/synthetic-wire.json > "$temp/repeat"
docker run "${opts[@]}" "${writer[@]}" "$image" --history /history/replay.db > "$temp/restarted"
diff -u "$temp/first" "$temp/repeat"
diff -u "$temp/first" "$temp/restarted"
printf '[{"observed_at":1797519600,"feed":{"header":{"gtfsRealtimeVersion":"2.0"},"entity":[]}}]' > "$temp/conflict.json"
if docker run "${opts[@]}" "${writer[@]}" "$image" --history /history/replay.db /history/conflict.json > "$temp/failed" 2> "$temp/error"; then
  echo "Conflicting import unexpectedly succeeded" >&2
  exit 1
fi
test ! -s "$temp/failed"
grep -q 'contradictory duplicate' "$temp/error"
docker run "${opts[@]}" "${writer[@]}" "$image" --history /history/replay.db > "$temp/after-conflict"
diff -u "$temp/first" "$temp/after-conflict"
python - "$temp/first" <<'PY'
import json
import sys
with open(sys.argv[1]) as stream:
    summary = json.load(stream)["summary"]
assert summary["unique_captures"] == 3
assert summary["incidents_closed"] == 1
assert summary["duplicate_captures_ignored"] == 0
PY
printf 'Container replay, wire parity and persistent idempotence passed.\n'
