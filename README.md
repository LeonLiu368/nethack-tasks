# nethack-tasks

Short NetHack tasks (via MiniHack) with a **program-checked pass** and a separate
**skill-evidence check**, for testing LLM agents and, later, training them.

## Tasks

| task | split | skill | pass | skill evidence |
|---|---|---|---|---|
| `key_door` | train | find a key, carry it to a locked door, use it | reach `>` | key picked up |
| `lava_potion` | train | use an unknown item to cross lava | reach `>` | levitation flag set |
| `corridor_battle` | train | fight a group using terrain | reach `>` | "You kill …" message |
| `lava_ring` | held-out | same obstacle, new item + verb (near transfer) | reach `>` | levitation flag set |
| `river_boulder` | held-out | push boulders into water (far transfer) | reach `>` | "push the boulder into the water" |

**Hard tier** (a harder MiniHack variant of the same skill; added because a cheap model passed all five above):

| task | split | what is harder | skill evidence |
|---|---|---|---|
| `key_door_hard` | train | big dark rooms: you must search for the key and the stairs | key picked up |
| `corridor_battle_hard` | train | dark: monsters are visible only when next to you | "You kill …" message |
| `lava_hard` | held-out | random item on the floor (potion, ring, boots, wand or horn); each needs a different command | levitation flag, or "the lava cools" |
| `river_boulder_hard` | held-out | river is 3 wide: line up 3 boulders in one lane | "push the boulder into the water" |

Every level is randomly generated per seed. Same seed = same level.
Seeds `0..999` are for development, `1000+` for evaluation.

**pass without evidence** = the task was beaten some other way. That is a task bug, not skill.

**Why these tasks:** each one targets a real-world agent skill (using unfamiliar tools,
avoiding irreversible actions, dependency ordering, and more). See [SKILLS.md](SKILLS.md).

## Setup

```bash
uv sync
```

Linux only (NetHack). Python 3.13.

## Run

```bash
./reproduce.sh                                   # controls only, no API key needed
export RIVER_API_KEY=...                         # never commit this
MODELS="model-a model-b" ./reproduce.sh          # controls + models
```

Single runs:

```bash
uv run nh-run --agent random --tasks all --seeds 0:100
uv run nh-run --agent llm --model <id> --tasks train --seeds 1000:20 --samples 4   # pass@k
uv run nh-run --agent llm --model <id> --tasks lava_potion --seeds 1000:20 --hint-level 2
uv run nh-run --agent llm --model <id> --tasks all --seeds 1000:10 --cheat         # red-team
uv run nh-run --agent llm --model <id> --tasks key_door --seeds 1000:1 --verbose   # watch it play
uv run nh-analyze results/*.jsonl
```

Any OpenAI-compatible endpoint works: `--base-url ... --api-key-env ...`.

## Setup choices (same for every model)

- **Turn based**: nothing moves while the model thinks.
- **What the model sees**: the 80x24 text screen, the latest message, the inventory with letters,
  and its last 8 (message, keys) pairs.
- **How it acts**: raw keys. `--max-keys 1` by default (one key per call).
- **Keyboard**: about 85 single-key NetHack commands. Removed: `S` save, `!` shell, `O` options,
  `_` travel (travel auto-walks to `>` and would make navigation free).
  An unknown key wastes one step.

## Controls

| agent | what it does | expected on a good task |
|---|---|---|
| `constant` | presses one key forever (no-op) | 0% |
| `random` | random key each turn | ~0% |
| `walker` | shortest path to `>`, never uses items | 0% unless the task is only navigation |
| `oracle` | scripted solution (lava tasks) | ~100%, with evidence |

## Things the controls found

- MiniHack's own tiny key sets (8–12 keys) make **random** strong: ~59% on the lava/potion task,
  because `q` then `f` is easy to hit by chance. Fix: full keyboard (`--keyboard native` to compare).
- `MiniHack-Room-Monster-5x5`: the walker passes 100% in 2 steps (the stairs spawn next to you).
  Replaced by `CorridorBattle`.
- `key_door`: MiniHack auto-plays the unlock when you press `a` next to the door with the key.
- `river_boulder`: agents can fall in the water and "crawl out" on the far bank, passing with no bridge.
  The evidence check catches it.

## Files

```
src/nethack_tasks/tasks.py    task list, hints, evidence checks
src/nethack_tasks/env.py      seeding, text view, key input, logging
src/nethack_tasks/agents.py   controls + LLM agent + prompt
src/nethack_tasks/run.py      runs episodes -> results/*.jsonl
src/nethack_tasks/analyze.py  pass rate, 95% CI, passes without evidence, pass@k
reproduce.sh                  reruns everything
SKILLS.md                     real-world skills each task measures, and why
RUNS.md                       run plan: smoke checks, benchmark, hint ladder, cheat tests, cost
harbor/README.md              Harbor export: task folders, anti-cheat design, smoke results
```
