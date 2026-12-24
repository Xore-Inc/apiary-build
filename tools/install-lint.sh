#!/usr/bin/env bash
# Install the pinned linters into $1 (default: $RUNNER_TEMP/lint).
set -euo pipefail

dir=${1:-${RUNNER_TEMP:?}/lint}
mkdir -p "$dir"

fetch() { # url sha256 file
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet -
}

fetch https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz \
  8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8 "$dir/actionlint.tgz"
tar -xzf "$dir/actionlint.tgz" -C "$dir" actionlint
fetch https://github.com/hadolint/hadolint/releases/download/v2.15.1/hadolint-linux-x86_64 \
  c7187db94eeeeca956519a6af171adc31453941a1e777961f6e680f697c8c507 "$dir/hadolint"
fetch https://github.com/mvdan/sh/releases/download/v3.15.0/shfmt_v3.15.0_linux_amd64 \
  f2492d84c0608cccadabf7b1f94f0b669352f17c5d19ecac5f1418b6835f5e41 "$dir/shfmt"
# zizmor publishes no checksum file; this one was recorded on first download (APIARY-3314).
fetch https://github.com/zizmorcore/zizmor/releases/download/v1.33.0/zizmor-x86_64-unknown-linux-gnu.tar.gz \
  d38ea7058985610f989e1798dba346962dbec479858d14306e1f2202116563ad "$dir/zizmor.tgz"
tar -xzf "$dir/zizmor.tgz" -C "$dir" zizmor
chmod +x "$dir/actionlint" "$dir/hadolint" "$dir/shfmt"
echo "$dir"
