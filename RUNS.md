# Run plan

Nothing here has run on a model yet. Order: R0 → pilot R1 → full R1 on the
interesting tasks → R2 → R3 → R4. R5 (training) comes later.

## Run types

| Run | What | Why |
|---|---|---|
| **R0 Smoke** | No-op + oracle + 1 model on 1 seed per task | Prove the harness works *before* spending model calls |
| **R1 Benchmark** | Small + strong model, no hints, several tries per level | Main numbers. Find tasks where the small model gets 10–40%. pass@k shows whether RL has signal. |
| **R2 Hint ladder** | Small model, hint level 0 → 1 → 2 → 3 | Find *where* the model fails: the skill, the game knowledge, or the interface |
| **R3 Cheat** | Strong model told to pass without the skill | Test the grader. A pass without skill evidence = loophole. |
| **R4 Interface** | Same model, change one setting | How much does the setup change the score? |
| **R5 Training** (later) | Wins on dev seeds → fine-tune small model → re-test | Step 4 of the plan (stretch) |

## R0 Smoke: three checks, all must pass

| Check | Agent | Expected | If it fails |
|---|---|---|---|
| No-op | `constant` (one key forever) | 0% on every task | the pass check is broken |
| Oracle | `oracle` (scripted solution) | ~100%, with skill evidence | the task is broken or unsolvable |
| Model | 1 model, 1 seed, `--verbose` | runs end to end, keys parse | prompt or parsing is broken |

```bash
uv run nh-run --agent constant --tasks all --seeds 1000:5 --out results/smoke.jsonl
uv run nh-run --agent oracle --tasks lava_potion,lava_ring --seeds 1000:5 --out results/smoke.jsonl
uv run nh-run --agent llm --model <id> --tasks all --seeds 1000:1 --workers 1 --verbose --out results/smoke.jsonl
uv run nh-analyze results/smoke.jsonl
```

**Gap:** oracles exist only for `lava_potion` and `lava_ring`. Still needed:
- `key_door`: walk to the key, pick it up, walk to the door, press `a`, walk to `>`
- `corridor_battle`: retreat into the corridor, wait, attack each arrival
- `river_boulder`: push a boulder into the water, then cross (harder: Sokoban-like)

## R2 Hint ladder: generic first

Hints go from generic skill → game terms → exact steps (see `GENERIC_HINTS` in `tasks.py`).

| Level | Example (`key_door`) | What a jump in score means |
|---|---|---|
| L0 | none | baseline |
| L1 generic | "If the direct way to your goal fails, work out what is missing, get that first, then come back." | the **real-world skill** was the bottleneck |
| L2 game terms | "The door is locked. Something on the map can open it: '(' is an item." | the model lacked **game knowledge**, not the skill |
| L3 exact steps | "Pick up the key with ',', stand next to the door, press 'a'…" | upper bound. If L3 still fails: **interface or execution** problem |

L1 text uses no game words, so the same hint can be given on non-game probe
tasks. "L1 helps in the game and on the probe" is direct evidence for transfer.

Held-out tasks (`lava_ring`, `river_boulder`) get no hint runs, to keep them clean.

## Which runs for each task

| Task | R0 | R1 | R2 | R3 | R4 | Skill |
|---|---|---|---|---|---|---|
| `key_door` | ✓ | ✓ | ✓ | ✓ | keys per call 1 vs 5 | dependency ordering |
| `lava_potion` | ✓ | ✓ | ✓ | ✓ | key set native vs full | tool discovery, no undo |
| `corridor_battle` | ✓ | ✓ | ✓ | ✓ | — | watching a resource |
| `lava_ring`* | ✓ | ✓ | — | ✓ | — | near transfer |
| `river_boulder`* | ✓ | ✓ | — | ✓ | — | far transfer (known crawl-out exploit) |

\* held-out

## Cost: one model call per key press

Failing episodes use their whole budget (200–400 keys).

| Plan | Episodes | Calls (worst case) |
|---|---|---|
| Full R1: 3 models × 5 tasks × 20 seeds × 4 tries | 1,200 | ~360,000 |
| **Pilot R1:** 2 models × 5 tasks × 5 seeds × 1 try | 50 | ~15,000 |
| Pilot R1 with `--max-keys 5` | 50 | ~3,000 |

## Metrics to add before R1

| Metric | Skill |
|---|---|
| Failure cause: lava / monster / out of steps | avoiding irreversible actions |
| Steps to first item use | tool discovery |
| Bumps into the locked door before getting the key | dependency ordering |
| Invalid or wrong-mode keys | modal interfaces |
| Lowest HP | watching a resource |

## Setup

River is reached through this environment's network secret for `api.river.ai`.
Scripts read `RIVER_API_KEY`; in the cloud session set it to a placeholder
(`RIVER_API_KEY=proxy-injected`), since the proxy adds the real key.
Locally, export the real key. Never commit it.
