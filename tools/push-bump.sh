#!/usr/bin/env bash
# Commit the changed pins and push them as bump/<kind>-<run id> (workflow side of bump-pr.sh).
#   push-bump.sh images "chore(images): new image digests"
#
# A run can be repeated, whole or only its failed jobs, after it has pushed already. Then the
# same pins push nothing, and other pins go on top of the branch as one more commit, so the
# branch and its pull request stay the only ones. Never a force push, and never over a commit
# that somebody else put on the branch.
set -euo pipefail

kind=$1
title=$2
held="$RUNNER_TEMP/held.txt"         # from images.py: images whose pin a person moves
settings="$RUNNER_TEMP/settings.txt" # from images.py: images that now start differently
bot="github-actions[bot]"
mail="41898282+github-actions[bot]@users.noreply.github.com"

summary() { tee -a "$GITHUB_STEP_SUMMARY"; }

if git diff --quiet; then
  [ ! -f "$held" ] || cat "$held" >>"$GITHUB_STEP_SUMMARY"
  echo "Every pin is current." | summary
  exit 0
fi
branch="bump/$kind-$GITHUB_RUN_ID"
git config user.name "$bot"
git config user.email "$mail"
git switch -q -c "$branch"
{
  echo "$title"
  echo
  echo "From $GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID. Only digests change:"
  echo
  git diff --name-only | sed 's/^/- /'
  for notes in "$settings" "$held"; do
    [ ! -f "$notes" ] || {
      echo
      cat "$notes"
    }
  done
  echo
  echo "After the merge, deploy each stack listed above."
} >"$RUNNER_TEMP/message"
git commit -qa -F "$RUNNER_TEMP/message"

remote=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$remote" ]; then
  git fetch -q origin "refs/heads/$branch"
  if git diff --quiet HEAD FETCH_HEAD; then
    echo "\`$branch\` has these pins already, nothing pushed." | summary
    exit 0
  fi
  base=$(git rev-parse HEAD~1)
  # Read whole before it is searched: a pipe into grep -q can fail with pipefail and let it pass.
  authors=$(git log --format='%ae %ce' "$base..FETCH_HEAD")
  if ! git merge-base --is-ancestor "$base" FETCH_HEAD ||
    { [ -n "$authors" ] && grep -qvxF "$mail $mail" <<<"$authors"; }; then
    echo "::error::$branch holds other commits than this run's, left alone"
    exit 1
  fi
  # This attempt's files, on top of what the earlier one pushed.
  next=$(git commit-tree "HEAD^{tree}" -p FETCH_HEAD -F "$RUNNER_TEMP/message")
  git reset -q --soft "$next"
fi
git push -q origin "HEAD:refs/heads/$branch"
echo "Pushed \`$branch\`. \`tools/bump-pr.sh $GITHUB_REPOSITORY\` opens the pull request." | summary
