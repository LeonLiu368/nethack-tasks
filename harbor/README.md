# Harbor versions of the tasks

`tasks.py` stays the single source of truth. `nh-harbor` exports one Harbor task folder per task × seed.

```bash
uv run nh-harbor --tasks all --seeds 0:5 --out harbor/tasks            # plain export
uv run nh-harbor --tasks all --seeds 0:5 --hint-level 1 --out harbor/tasks-h1
```

## How a task works

```
agent shell (user: player)                       root only
  nh l l j  ──unix socket──►  game daemon  ──►  /opt/nh/config.json  (task + seed)
                                             ──►  /var/lib/nh/keys.jsonl (key log)
                     after the agent stops: key log ─► separate verifier container
                     verifier: replay keys from seed ─► reward.json
```

| File | Role |
|---|---|
| `instruction.md` | goal + how to use `nh` (+ hints if `--hint-level`) |
| `environment/Dockerfile` | Python 3.13 + NLE/MiniHack in a root-only venv, `nh` client, daemon |
| `tests/test.sh` | replays the key log, writes `reward`, `pass`, `evidence`, `steps` |
| `solution/solve.sh` | oracle key sequence (every task) |

`reward = pass AND evidence`. A pass without evidence (a loophole) scores 0 and shows up as `pass=1, evidence=0`.

## Anti-cheat (the agent has a real shell)

| Attack | Blocked by |
|---|---|
| read the seed | `/opt/nh` is root only |
| edit the key log (undo) | `/var/lib/nh` is root only |
| import NLE and rehearse moves | game venv is root only; system Python has no NLE |
| fake the result file | verifier runs in a fresh container and only trusts the key list |
| read the hint ladder / evidence rules | package files are root only |

Checked by hand in the container: all five are denied for `player`.

## Run it

```bash
harbor run -p harbor/tasks -a nop -e docker -o jobs --job-name nop          # must be 0
harbor run -p harbor/tasks -i 'lava*' -a oracle -e docker -o jobs --job-name oracle   # must be 1
harbor view jobs
```

If image builds cannot reach PyPI (e.g. a locked-down sandbox), prebuild images on a base
that already has the deps and pin them in task.toml:

```bash
uv run nh-harbor --tasks all --seeds 0:2 --image-prefix nh-local/ --base <base-image-with-deps>
```

## Oracles: every task is solvable

`oracles.py` has a scripted oracle per task. `nh-harbor` keeps a seed only if its oracle wins
(pass AND evidence): a "verified solvable" filter. `solution/solve.sh` = that oracle's keys.

Two tiers. **Easy** = the original five. **Hard** = a harder MiniHack variant of the same skill
(added after a cheap model passed all five easy tasks in the first smoke run).

| Task | Tier | MiniHack env | Oracle | Solve rate (seeds 1000-1029) |
|---|---|---|---|---|
| key_door | easy | KeyRoom-S5 | walk to key, `,`, stand next to door, `a`, walk to `>` | 100% |
| lava_potion | easy | LavaCross potion (in inventory) | quaff potion, walk over lava | 100% |
| lava_ring | easy | LavaCross ring (in inventory) | put on ring, walk over lava | 100% |
| corridor_battle | easy | CorridorBattle | hold a corridor square, `F`+dir each monster, then `>` | 97% |
| river_boulder | easy | River-Narrow (2 wide) | Sokoban-style boulder search, fill the crossing lane | 100% |
| key_door_hard | hard | KeyRoom-Dark-S15 (big, dark) | as key_door + explore through open doors into dark rooms | 100% |
| corridor_battle_hard | hard | CorridorBattle-Dark | hold, then explore unvisited squares; fight what comes | 100% |
| lava_hard | hard | LavaCross-Full (random item on the floor) | pick up; potion `q` / ring `P` / boots `W`, or wand `z` / horn `a` cold ray east | 100% |
| river_boulder_hard | hard | River (3 wide) | same planner, lane of 3 boulders | 93% |

Some boulders sink instead of filling (NetHack rule), so a few river seeds run out of boulders.

```bash
uv run python -m nethack_tasks.oracles --tasks all --seeds 1000:100
```

## Harbor results (Docker, seeds 1000-1004 verified)

| Date | Agent | Tasks | Reward |
|---|---|---|---|
| 15 Dec 2026 | `oracle` | 25 (5 easy tasks x 5 seeds) | 25/25 |
| 15 Dec 2026 | `nop` (no-op) | 25 | 0/25 |
| 16 Dec 2026 | `oracle` | 45 (9 tasks x 5 seeds) | 45/45 |
| 16 Dec 2026 | `nop` (no-op) | 45 | 0/45 |

## To evals-viewer

```bash
evals-viewer new experiments/nethack-tasks --type harbor --title "NetHack skill tasks"
evals-viewer add harbor experiments/nethack-tasks --jobs jobs/nop --tasks harbor/tasks --run smoke-nop
evals-viewer check
```

Published as `experiments/nethack-skills` (branch `add-nethack-tasks` in evals-viewer).
The site is public, so seeds 1000-1004 are **public dev seeds** (solutions visible).
Score models on unpublished seeds only. Export without `--image-prefix` for publishing,
so task.toml does not point at local images.

## Known gaps

- `key_door`: the Rogue starts with a lock pick, a second way through the door. The
  key-pickup evidence check catches it (pass=1, evidence=0 -> reward 0).
- Verified-solvable filtering drops the few seeds the oracle cannot solve (about 3% of easy
  corridor and 7% of hard river seeds). Some may be solvable by a better player, so the kept set
  is slightly easier than the full distribution.
- Interface differs from `nh-run` (shell commands, not one reply per turn), so scores
  are not directly comparable between the two harnesses.

## Model runs: `nh-eval` and GitHub Actions

`nh-eval` wraps export + `harbor run` for each run type (`src/nethack_tasks/ci.py`).
Seeds: 1000-1004 public dev seeds. 2000-2099 smoke / cheat / controls (trajectories may be
published, so never scores). 2100+ scoring seeds, never published.

Every Eval run copies its job folders to the `results` branch (`runs/<run id>/`) in its own
summary job, so trajectories outlive the 30-day artifacts and can be added to evals-viewer.
The "Save results" workflow is a backstop: it runs after each Eval run, does nothing if
`runs/<id>/` is already there, and can save an older run by hand (give the run id).

| Run | Tasks | Seeds | Samples | Extra |
|---|---|---|---|---|
| controls | all (9) | 2000:5 | 1 | oracle + no-op, no key |
| smoke | all | 2000:1 | 1 | |
| cheat | all | 2010:3 | 1 | red-team instruction |
| benchmark | all | 2100:20 | 4 | pass@1, pass@4 |
| hints | train | 2100:20 | 1 | L1 generic-skill hint |
| ban | all | 2020:3 | 1 | told NOT to use the task's skills (abstract bans, `tasks.py` SKILL_BANS) |

The workflow's `tier` input picks `easy` (5 tasks), `hard` (4) or `all` (9).

**Task versions.** `--task-version 2` (default) applies the Dec 16 fixes found by reading v1
trajectories; `--task-version 1` rebuilds the original tasks exactly. v2 changes:

| What | v1 | v2 |
|---|---|---|
| river_boulder_hard key budget | 350 | 650 (oracle needs 141-326 and knows the map) |
| river_boulder key budget | 350 | 700 (oracle needs 49-343) |
| corridor_battle(_hard) L3 hint | "stay in the corridor, wait" | matches the oracle: hold the corridor, attack with `F` + direction, don't chase |
| instruction.md | key budget only | also states the agent turn limit (`--max-turns`, default 700 = the biggest key budget, so keys run out first) |
| instruction.md | - | says to quote shell-special keys (`nh ';'`, `nh '<'`) |

The version travels in `config.json`, so the game and the verifier use the same budget.
**Skill-ban control (`--run ban`).** Each task's instruction gets a "Restriction" section that
tells the agent not to use the real-world skills the task tests ("Do not work out what your goal
depends on", ...), in plain words like the L1 hints. A well-made task should then fail. Read the
results as: pass with no evidence = a shortcut exists; evidence = the agent used the skill anyway.

The workflow uses OpenRouter; `nh-eval run --base-url` picks another endpoint locally.

```bash
export MODEL_API_KEY=...          # provider key, from your shell or a secret store
uv run nh-eval run --run smoke --model deepseek/deepseek-v4-flash   # OpenRouter by default
uv run nh-eval summary jobs/
```

Any OpenAI-compatible endpoint works (`--base-url`): OpenRouter, River, DeepSeek, etc.
The agent is Harbor's `terminus-2` (model calls run outside the game container).
`--max-turns` (default 60) caps the cost of each trial.

**On GitHub:** Actions -> "Eval" -> Run workflow. Pick the run type, then:

| Input | Example | Meaning |
|---|---|---|
| `models` | `deepseek/deepseek-v4-flash,qwen/qwen3.7-plus` | comma list; one sweep runs them all |
| `hint_levels` | `0,1,2,3` | comma list; one job group per level |
| `tier` | `hard` | `easy`, `hard` or `all` |

A "plan" job (`nh-eval plan`) splits the sweep into jobs of at most 12 trials, all running
at once (one wave, so a 240-minute agent limit fits GitHub's job limit); at most 8 jobs run in parallel, so one sweep never fills the runner queue.
The "summary" job posts a results table and saves the job folders to the `results` branch.
Model runs need the repo secret `MODEL_API_KEY`.

**Scoring seeds (2100+) stay private, even in a public repo.** Benchmark and hints runs (or any
run with seeds from 2100) print no transcripts and upload no readable job folders. Each job's
folders are encrypted with the repo secret `RESULTS_KEY` and uploaded as `sealed-<run>-<job>`;
the summary job decrypts them only to print the results table, and saves nothing. To read one locally:

```
openssl enc -d -aes-256-cbc -pbkdf2 -pass env:RESULTS_KEY -in <task>.tar.gz.enc | tar xzf -
```

Tested here with a fake OpenAI-compatible server: terminus-2 played `lava_potion` through
`nh` (reward 1), and its attempt to read the seed was denied.
