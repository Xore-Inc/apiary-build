#!/usr/bin/env bash
# Open the pull request for the newest digest-bump branch of a module repository.
#
# The organization doesn't let GitHub Actions create pull requests, so the workflows push a
# branch bump/<kind>-<run id> and an operator's machine opens the PR, by hand or from a timer.
# A PR opened by a person also starts its checks.
#
# Afterwards every bump/images-<run id> branch older than the newest one is deleted, with or
# without a pull request: the newest holds all digests.
#
#   tools/bump-pr.sh Xore-Inc/apiary-sensors [more repositories...]
#   DRY_RUN=1 tools/bump-pr.sh ...             print what would happen
#
# Needs gh, logged in with the right to open pull requests.
set -euo pipefail

[ "$#" -gt 0 ] || {
  sed -n '2,14p' "$0" >&2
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
  # No label here: adding one is a second event, which starts CI a second time and leaves a
  # cancelled run on the pull request (#30).
  pr=$(gh pr create -R "$repo" --base main --head "$branch" --title "$title" --body "$body")
  echo "$repo: $pr"
  # One open bump per kind: the newest replaces the others. Only branches of the repository
  # itself count, never a fork's branch of the same name.
  gh pr list -R "$repo" --state open --limit 200 --json url,headRefName,isCrossRepository \
    --jq ".[] | select(.isCrossRepository | not) | select(.headRefName != \"$branch\") | select(.headRefName | startswith(\"bump/$kind-\")) | .url" |
    while read -r old; do
      gh pr close "$old" --delete-branch --comment "Replaced by $pr."
    done
}

# "<run id> <commit>" of each image branch, oldest first. Only names that end in the run id.
image_branches() {
  gh api --paginate "repos/$1/git/matching-refs/heads/bump/images-" --jq '.[] | "\(.ref) \(.object.sha)"' |
    sed -nE 's#^refs/heads/bump/images-([0-9]+) ([0-9a-f]+)$#\1 \2#p' | sort -n
}

delete_overtaken() {
  local repo=$1 before now newest id commit
  before=$(image_branches "$repo")
  newest=$(tail -n 1 <<<"$before" | cut -d' ' -f1)
  while read -r id commit; do
    [ "$id" != "$newest" ] || continue # also ends a list without a branch
    if [ -n "${DRY_RUN:-}" ]; then
      echo "$repo: would delete bump/images-$id ($commit)"
      continue
    fi
    # Read again: still the same commit, and still a newer branch beside it.
    now=$(image_branches "$repo")
    if ! grep -qx "$id $commit" <<<"$now" || [ "$(tail -n 1 <<<"$now" | cut -d' ' -f1)" = "$id" ]; then
      echo "$repo: bump/images-$id changed meanwhile, left alone"
      continue
    fi
    gh api -X DELETE "repos/$repo/git/refs/heads/bump/images-$id"
    echo "$repo: deleted bump/images-$id ($commit)"
  done <<<"$before"
}

for repo in "$@"; do
  for kind in images base upstream; do
    open_newest "$repo" "$kind"
  done
  delete_overtaken "$repo"
done
