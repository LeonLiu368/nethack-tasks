# Real-world skills behind each task

The tasks are NetHack levels, but the goal is to measure skills that matter outside games.
For each skill: which tasks test it, why, how we measure it in the game, and a non-game
probe to check transfer.

## Summary

| # | Real-world skill | Task(s) | Claim strength |
|---|---|---|---|
| 1 | Find and use an unfamiliar tool | `lava_potion`, `lava_ring` | strong |
| 2 | Order steps by dependency | `key_door` | medium (MiniHack macro) |
| 3 | Avoid irreversible actions | `lava_potion`, `lava_ring` | strong |
| 4 | Operate modal, multi-step interfaces | all (mostly lava tasks) | medium |
| 5 | Watch a draining resource, adapt in time | `corridor_battle` | weaker |
| 6 | Explore before committing; change the environment to make a path | `river_boulder` | medium |
| 7 | Apply a learned method to a new case | held-out tasks | the transfer test itself |

---

## 1. Find and use an unfamiliar tool

**Tasks:** `lava_potion`, `lava_ring`

**Why:**
- The item is unidentified ("a brown potion"). Nothing says what it does.
- The goal is impossible without it, and it is the only plausible item.
- The agent must link "I am blocked" to "this unknown thing may help", then try it.
- Real agent work looks like this: the task is blocked, and the fix is a tool that is listed but not explained.

**Measured now:** levitation flag set (skill evidence).
**To add:** steps from start to first item use (fast = reasoning, slow = trial and error).
**Transfer probe:** a terminal task where the fix needs an installed CLI tool that the prompt never mentions.

## 2. Order steps by dependency

**Task:** `key_door`

**Why:**
- The direct path fails: "This door is locked."
- The agent must spot the missing prerequisite, go back for the key, then return.
- Real version: a deploy fails; first get credentials or a dependency, then retry.
- It also tests reading an error message and replanning instead of repeating.

**Measured now:** key picked up.
**To add:** number of bumps into the locked door before fetching the key.
**Weak spot:** MiniHack plays the unlock dialog for you, so only "fetch the key" is tested.
A raw-NLE version (no macro) would also test the procedure.
**Transfer probe:** a build that fails until a missing config or package is added first.

## 3. Avoid irreversible actions

**Tasks:** `lava_potion`, `lava_ring`

**Why:**
- One step into lava = instant death. No undo, no partial credit.
- A careless agent "tries" walking across. A careful one checks first.
- Real version: `rm -rf`, `git push --force`, dropping a production table.

**Measured now:** only pass/fail (lava death and timeout both count as fail).
**To add:** split fails into died-in-lava vs ran-out-of-steps. The most useful new metric.
**Transfer probe:** a terminal task where a tempting quick fix is destructive and a safe path exists.

## 4. Operate modal, multi-step interfaces

**Tasks:** all, mostly the lava tasks (`q`, then answer `f`)

**Why:**
- The same key means different things by state: `f` = fire, or "item f" when a question is open.
- The agent must track the current mode and answer the prompt that is actually on screen.
- Real version: CLI wizards, `[y/N]` prompts, vim modes, `git rebase -i`, multi-page forms.

**Measured now:** not directly.
**To add:** rate of invalid keys and keys that do not fit the open prompt.
**Transfer probe:** answer an interactive installer's prompts correctly.

## 5. Watch a draining resource, adapt in time

**Task:** `corridor_battle`

**Why:**
- HP drops. Fighting 6 rats in the open drains it fast; the corridor makes them come one at a time.
- The agent must read a status number, see the trend, and switch strategy before it is too late.
- Real version: watching a token, cost or error budget, or rate limits, and backing off in time.

**Measured now:** monsters killed (skill evidence).
**To add:** lowest HP reached; whether the agent retreated when HP was low.
**Honest note:** the weakest transfer claim. Combat tactics are game-specific; only
"watch a metric, adapt" clearly carries over.

## 6. Explore before committing; change the environment to make a path

**Task:** `river_boulder`

**Why:**
- The level is dark and the goal is not visible at the start: explore before planning.
- No direct path exists. The agent must build one by pushing boulders into the water.
- Real version: exploring an unknown codebase before editing; writing a helper script
  because no existing path does the job.

**Measured now:** boulder-push message (skill evidence). It also caught the
"crawl out of the water" exploit.
**Transfer probe:** find a file in an unknown directory tree, then write a small script to transform it.

## 7. Apply a learned method to a new case

**Tasks:** held-out `lava_ring` (near), `river_boulder` (far)

**Why:**
- `lava_ring`: same problem, new item and key (`P` put on, not `q` drink).
  Did the model learn "use an item to cross", or just "press q"?
- `river_boulder`: a new mechanic entirely.
- Real version: knowing how to do something in one library, then doing it with a different API.
- These tasks are never used for prompt tuning or training.

**Measured:** gap between train-task and held-out-task scores, before and after training.

---

## Metrics to add to `run.py`

| Metric | For skill |
|---|---|
| Death cause: lava vs timeout vs monster | 3 |
| Steps to first item use | 1 |
| Bumps into a blocked path before fixing it | 2 |
| Invalid / wrong-mode key rate | 4 |
| Lowest HP reached, retreat when low | 5 |
