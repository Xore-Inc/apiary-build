#!/usr/bin/env bash
# Commit the changed pins and push them as bump/<kind>-<run id> (workflow side of bump-pr.sh).
#   push-bump.sh images "chore(images): new image digests"
set -euo pipefail

kind=$1
title=$2
held="$RUNNER_TEMP/held.txt" # from images.py: images whose pin a person moves
if git diff --quiet; then
  [ ! -f "$held" ] || cat "$held" >>"$GITHUB_STEP_SUMMARY"
  echo "Every pin is current." | tee -a "$GITHUB_STEP_SUMMARY"
  exit 0
fi
branch="bump/$kind-$GITHUB_RUN_ID"
git config user.name "github-actions[bot]"
git config user.email "41898296+github-actions[bot]@users.noreply.github.com"
git switch -q -c "$branch"
{
  echo "$title"
  echo
  echo "From $GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID. Only digests change:"
  echo
  git diff --name-only | sed 's/^/- /'
  [ ! -f "$held" ] || {
    echo
    cat "$held"
  }
  echo
  echo "After the merge, deploy each stack listed above."
} >"$RUNNER_TEMP/message"
git commit -qa -F "$RUNNER_TEMP/message"
git push -q origin "$branch"
echo "Pushed \`$branch\`. \`tools/bump-pr.sh $GITHUB_REPOSITORY\` opens the pull request." |
  tee -a "$GITHUB_STEP_SUMMARY"
