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
# GitHub refuses files over 100 MB. Raw terminal logs (agent/*.pane) can reach GBs when an agent
# floods the screen; the viewer only needs trajectory.json. Drop big files and list them.
big=$(find "$dest" -type f -size +50M)
if [ -n "$big" ]; then
  echo "$big" | while read -r f; do echo "${f#"$dest"/} $(du -m "$f" | cut -f1) MB"; done > "$dest/SKIPPED_LARGE_FILES.txt"
  echo "$big" | xargs rm -f
  echo "::warning::skipped $(echo "$big" | wc -l) file(s) over 50 MB, listed in $dest/SKIPPED_LARGE_FILES.txt"
fi
git add runs
git commit -qm "results: eval run $run_id" || { echo "nothing new"; exit 0; }
# Parallel saves only race on the push: rebase and retry with a random wait.
for _ in $(seq 1 12); do
  if out=$(git push -q origin HEAD:results 2>&1); then echo "saved to results:$dest"; exit 0; fi
  echo "$out"
  # A refused push (file too big, hook) fails the same way every time: stop.
  if grep -q "pre-receive hook declined" <<<"$out"; then break; fi
  sleep $((RANDOM % 20 + 5))
  git fetch -q origin results && git rebase -q FETCH_HEAD
done
echo "::error::could not push to the results branch"; exit 1
