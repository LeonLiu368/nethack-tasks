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
| `solution/solve.sh` | oracle key sequence (lava tasks only, for now) |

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

| Task | Oracle | Solve rate (seeds 1000-1099) |
|---|---|---|
| key_door | walk to key, `,`, stand next to door, `a`, walk to `>` | 100% |
| lava_potion | quaff potion, walk over lava | 100% |
| lava_ring | put on ring, walk over lava | 100% |
| corridor_battle | hold a corridor square, `F`+dir each monster, then `>` | 85% |
| river_boulder | fill the cheapest crossing with pushed boulders, explore east | 77% |

```bash
uv run python -m nethack_tasks.oracles --tasks all --seeds 1000:100
```

## Harbor results (15 Dec 2026, Docker, seeds 1000-1004 verified)

| Agent | Tasks | Reward |
|---|---|---|
| `oracle` | 25 (5 tasks x 5 seeds) | 25/25 |
| `nop` (no-op) | 25 | 0/25 |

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
- Verified-solvable filtering drops ~15% (corridor) and ~23% (river) of seeds; some may be
  solvable by a better oracle, so the kept set is slightly easier than the full distribution.
- Interface differs from `nh-run` (shell commands, not one reply per turn), so scores
  are not directly comparable between the two harnesses.
