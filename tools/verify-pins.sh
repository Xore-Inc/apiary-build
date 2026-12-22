#!/usr/bin/env bash
# Verify every image digest that the uncommitted change adds: only an image that the calling
# repository's own workflow built may be pinned. No new digest is fine.
set -euo pipefail

tools=$(dirname "$0")
added=$(git diff -U0 | sed -n '/^+[^+]/p')
images=$(grep -oE 'ghcr\.io/xore-inc/[a-z0-9._-]+@sha256:[0-9a-f]{64}' <<<"$added" | sort -u || true)
for image in $images; do
  "$tools/ci-retry.sh" -- gh attestation verify "oci://$image" --repo "$GITHUB_REPOSITORY" \
    --signer-repo Xore-Inc/apiary-build
done
