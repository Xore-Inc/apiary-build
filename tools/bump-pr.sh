#!/usr/bin/env bash
# Open the pull request for the newest digest-bump branch of a module repository.
#
# The organization doesn't let GitHub Actions create pull requests, so the workflows push a
# branch bump/<kind>-<run id> and an operator's machine opens the PR, by hand or from a timer.
# A PR opened by a person also starts its checks.
#
#   tools/bump-pr.sh Xore-Inc/apiary-sensors [more repositories...]
#   DRY_RUN=1 tools/bump-pr.sh ...             print what would happen
#
# Needs gh, logged in with the right to open pull requests.
set -euo pipefail

[ "$#" -gt 0 ] || {
  sed -n '2,12p' "$0" >&2
  exit 2
}

open_newest() {
  local repo=$1 kind=$2 branch message title body pr old
  branch=$(gh api --paginate "repos/$repo/git/matching-refs/heads/bump/$kind-" --jq '.[].ref' |
    sed 's#^refs/heads/##' | sort -t- -k2 -n | tail -n 1)
  [ -n "$branch" ] || return 0
  # A branch that already had a pull request, open or closed, was dealt with.
  if [ -n "$(gh pr list -R "$repo" --head "$branch" --state all --json isCrossRepository \
    --jq '.[] | select(.isCrossRepository | not) | "seen"')" ]; then
    echo "$repo: $branch already has its pull request"
    return 0
  fi
  if [ "$(gh api "repos/$repo/compare/main...$branch" --jq '.files | length')" = 0 ]; then
    echo "$repo: main already has everything in $branch"
    return 0
  fi
  message=$(gh api "repos/$repo/commits/$branch" --jq .commit.message)
  title=${message%%$'\n'*}
  body=${message#*$'\n'}
  if [ -n "${DRY_RUN:-}" ]; then
    printf '%s: would open %s: %s\n%s\n' "$repo" "$branch" "$title" "$body"
    return 0
  fi
  pr=$(gh pr create -R "$repo" --base main --head "$branch" --label digest-bump \
    --title "$title" --body "$body")
  echo "$repo: $pr"
  # One open bump per kind: the newest replaces the others.
  gh pr list -R "$repo" --label digest-bump --state open --json url,headRefName \
    --jq ".[] | select(.headRefName != \"$branch\") | select(.headRefName | startswith(\"bump/$kind-\")) | .url" |
    while read -r old; do
      gh pr close "$old" --delete-branch --comment "Replaced by $pr."
    done
}

for repo in "$@"; do
  for kind in images base upstream; do
    open_newest "$repo" "$kind"
  done
done
