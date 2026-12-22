#!/usr/bin/env bash
# The image starts as nobody and reports the commit it was built from.
set -euo pipefail
[ "$(docker run --rm "$IMAGE")" = "$GITHUB_SHA" ]
[ "$(docker run --rm "$IMAGE" id -u)" = 65534 ]
