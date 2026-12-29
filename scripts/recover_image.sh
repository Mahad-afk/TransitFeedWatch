#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 || ! $2 =~ ^[0-9a-f]{40}$ ]]; then
  echo "Usage: bash scripts/recover_image.sh EXTRACTED_ARTIFACT FULL_COMMIT_SHA" >&2
  exit 2
fi
artifact="$(cd -- "$1" && pwd)"
image="transitfeedwatch:$2"
cd "$(dirname "$0")/.."
expected="$(cat "$artifact/image.sha256")"
if [[ ! $expected =~ ^[0-9a-f]{64}[[:blank:]][[:blank:]]image\.tar\.gz$ ]]; then
  echo "Invalid image archive checksum file" >&2
  exit 1
fi
(cd "$artifact" && sha256sum -c image.sha256)
gzip -dc "$artifact/image.tar.gz" | docker load
test "$(docker image inspect --format '{{.Id}}' "$image")" = "$(cat "$artifact/image-id")"
bash scripts/smoke_container.sh "$image"
