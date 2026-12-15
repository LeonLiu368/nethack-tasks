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

## Smoke results (15 Dec 2026, Docker, 2 seeds per task)

| Agent | Tasks | Reward |
|---|---|---|
| `nop` (no-op) | all 10 | 0/10 |
| `oracle` | 4 lava tasks | 4/4 |

## To evals-viewer

```bash
evals-viewer new experiments/nethack-tasks --type harbor --title "NetHack skill tasks"
evals-viewer add harbor experiments/nethack-tasks --jobs jobs/nop --tasks harbor/tasks --run smoke-nop
evals-viewer check
```

Tested locally: imports cleanly. Before publishing (the site is public), drop `solution/` and
`tests/config.json` (the seed), or publish only seeds that are never used for scoring.

## Known gaps

- Oracles still missing for `key_door`, `corridor_battle`, `river_boulder`.
- `key_door`: the Rogue starts with a lock pick, a second way through the door. The
  key-pickup evidence check catches it (pass=1, evidence=0 → reward 0).
- Interface differs from `nh-run` (shell commands, not one reply per turn), so scores
  are not directly comparable between the two harnesses.
