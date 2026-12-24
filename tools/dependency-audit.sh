#!/usr/bin/env bash
# dependency-audit.sh -- APIARY-3515: audit every dependency the current repository's
# lockfiles and manifests pin, and fail on a fixable HIGH or CRITICAL advisory in our own.
#
#   tools/dependency-audit.sh [REPORT_DIR]
#
# trivy reads the lockfiles themselves; --file-patterns adds the hash-pinned locks of the
# Python images (requirements*.lock and requirements.<name>.txt), which its default file
# names do not cover.
set -euo pipefail

tools=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$(git rev-parse --show-toplevel)"
out=${1:-$(mktemp -d)}
mkdir -p "$out"
trivy=$("$tools/install-trivy.sh" --print-path)

"$trivy" fs --quiet --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed \
  --skip-dirs .git --skip-dirs node_modules --skip-dirs .apiary-build \
  --file-patterns 'pip:(^|/)requirements[^/]*\.(txt|lock)$' \
  --format json --output "$out/all.json" .
python3 "$tools/check-dependency-audit.py" "$out/all.json" | tee "$out/summary.txt"
