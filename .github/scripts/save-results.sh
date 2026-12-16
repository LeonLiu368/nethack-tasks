#!/usr/bin/env bash
# Copy Harbor job folders to the `results` branch under runs/<run id>/ and push.
# Usage: save-results.sh <run id> <folder holding job folders>
# Used by the Eval workflow (end of each run) and by Save results (older runs, by hand).
set -euo pipefail
run_id=$1
src=$(realpath "$2")
if [ -z "$(ls -A "$src" 2>/dev/null)" ]; then echo "no job folders in $src"; exit 0; fi

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
wt=$(mktemp -d)
trap 'cd / && git -C "$OLDPWD" worktree remove --force "$wt" 2>/dev/null || true' EXIT
if git ls-remote --exit-code --heads origin results >/dev/null; then
  git fetch -q origin results
  git worktree add -q --detach "$wt" origin/results
else
  git worktree add -q --detach "$wt"
  (cd "$wt" && git checkout -q --orphan "results-$run_id" && git rm -rq --cached --ignore-unmatch . && git clean -fdq)
fi
cd "$wt"
dest="runs/$run_id"
rm -rf "$dest" && mkdir -p "$dest"
cp -r "$src"/. "$dest"/
git add runs
git commit -qm "results: eval run $run_id" || { echo "nothing new"; exit 0; }
# Parallel saves only race on the push: rebase and retry with a random wait.
for _ in $(seq 1 12); do
  git push -q origin HEAD:results && { echo "saved to results:$dest"; exit 0; }
  sleep $((RANDOM % 20 + 5))
  git fetch -q origin results && git rebase -q FETCH_HEAD
done
echo "::error::could not push to the results branch"; exit 1
