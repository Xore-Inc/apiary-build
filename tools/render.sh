#!/usr/bin/env bash
# Rewrite the generated files of the calling repository: its own command ($RENDER), or
# platform.json from the stack files when it has none.
set -euo pipefail

if [ -n "${RENDER:-}" ]; then
  bash -euo pipefail -c "$RENDER"
elif [ -f platform.json ]; then
  python3 "$(dirname "$0")/platform_file.py" build --repo "${GITHUB_REPOSITORY#*/}" --write
fi
