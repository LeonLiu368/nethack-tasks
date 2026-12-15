"""Export the tasks in tasks.py as Harbor task folders (one folder per task x seed).

  uv run nh-harbor --tasks all --seeds 0:5 --out harbor/tasks
  uv run nh-harbor --tasks lava_potion --seeds 0:3 --hint-level 1 --out harbor/tasks-h1

tasks.py stays the single source of truth. Each folder:

  task.toml              metadata, agent runs as `player`, separate verifier, key-log artifact
  instruction.md         goal + how to use `nh` (+ hints if --hint-level > 0)
  environment/           Dockerfile, the game package, seed (root-only in the image)
  tests/                 test.sh + config.json (task, seed) -> replay + reward.json
  solution/solve.sh      oracle key sequence (lava tasks only, for now)
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import textwrap
from pathlib import Path

from .agents import OracleAgent
from .env import TaskEnv
from .tasks import TASKS

PKG_DIR = Path(__file__).parent
ORACLE_TASKS = {"lava_potion", "lava_ring"}
# Copied into each image: the engine and verifier only need these.
PKG_FILES = ["__init__.py", "env.py", "tasks.py", "engine.py", "daemon.py", "verify.py"]

# BASE lets a local test reuse a prebuilt image (see harbor/README.md). Default: plain Python.
DOCKERFILE = """\
ARG BASE=python:3.13-slim
FROM ${BASE}

# Game stack in a root-only venv: the agent cannot import NLE to rehearse moves.
RUN [ -x /opt/nh/venv/bin/python ] || python -m venv /opt/nh/venv
# minihack's setup.py calls `git` and only tolerates it failing, not missing: stub it.
RUN printf '#!/bin/sh\\nexit 1\\n' > /usr/local/bin/git && chmod +x /usr/local/bin/git \\
 && /opt/nh/venv/bin/pip install --no-cache-dir "nle==1.3.0" "minihack==1.0.2" "setuptools<81" \\
 && rm /usr/local/bin/git

COPY nethack_tasks/ /opt/nh/venv/lib/python3.13/site-packages/nethack_tasks/
COPY entrypoint.sh /opt/nh/bin/entrypoint
COPY nh.py /usr/local/bin/nh
RUN useradd -m -s /bin/bash player && mkdir -p /var/lib/nh /run/nh \\
 && chmod 755 /opt/nh/bin/entrypoint /usr/local/bin/nh

# Per-task layer last, so all tasks share the layers above.
COPY config.json /opt/nh/config.json
RUN chmod -R go-rwx /opt/nh /var/lib/nh && chmod 711 /opt/nh /opt/nh/bin && chmod 755 /opt/nh/bin/entrypoint

# Starts the root game daemon, then runs Harbor's command. The healthcheck in
# task.toml starts it too, for sandboxes that skip ENTRYPOINT.
ENTRYPOINT ["/opt/nh/bin/entrypoint"]
WORKDIR /home/player
"""

ENTRYPOINT_SH = """\
#!/bin/sh
/opt/nh/venv/bin/python -I -m nethack_tasks.daemon ensure >/dev/null 2>&1
exec "$@"
"""

# The client runs as `player` with the system Python. It only talks to the socket.
NH_PY = """\
#!/usr/local/bin/python3 -I
\"\"\"nh: play the NetHack game. `nh` shows the screen, `nh <key> ...` presses keys, `nh help` lists keys.\"\"\"
import json, socket, sys

s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.connect("/run/nh/nh.sock")
except OSError:
    sys.exit("nh: the game is not running")
s.sendall((json.dumps({"args": sys.argv[1:]}) + "\\n").encode())
reply = json.loads(s.makefile("rb").readline())
print(reply["text"])
sys.exit(reply["code"])
"""

TEST_SH = """\
#!/bin/bash
# Separate verifier container: replay the collected key log from the seed.
mkdir -p /logs/verifier
/opt/nh/venv/bin/python -I -m nethack_tasks.verify \\
  --config /tests/config.json --keys /var/lib/nh/keys.jsonl --out /logs/verifier
"""

LEGEND = """\
Map legend: `@` is you. `.` floor. `|` and `-` walls. `+` door. `>` stairs down.
`}` water or lava. `(` tool, `!` potion, `=` ring, `` ` `` boulder. Letters are monsters.
Movement: `k` north, `j` south, `h` west, `l` east, `y` `u` `b` `n` diagonals."""


def instruction(task, budget: int, hint_level: int) -> str:
    hints = task.hints[:hint_level]
    hint_md = ("\n## Hints\n" + "\n".join(f"- {h}" for h in hints) + "\n") if hints else ""
    return f"""# NetHack

A game of NetHack is running on this machine. You play it only with the `nh` command.

## Goal
{task.goal_text}

## How to play
- `nh` shows the screen, the last game message and your inventory.
- `nh <key> [<key> ...]` presses keys in order, then shows the screen.
  One key per argument. Example: `nh l l j` moves east, east, south.
  Write ESC and ENTER as words: `nh ESC`.
- `nh help` lists every allowed key.
- When the game asks a question (for example `What do you want to eat? [g or ?*]`,
  `In what direction?`, `[yn]`), answer with the next key.

{LEGEND}

## Rules
- You have {budget} key presses in total. Keys the game does not accept still count.
- There is no undo, and the game cannot be restarted.
- The episode ends when you reach the goal, die, or run out of key presses.
{hint_md}"""


def task_toml(task, seed: int, hint_level: int, name: str, image: str | None = None) -> str:
    image_line = f'docker_image = "{image}"\n        ' if image else ""
    return textwrap.dedent(f"""\
        schema_version = "1.4"
        artifacts = ["/var/lib/nh/keys.jsonl"]

        [task]
        name = "nethack-tasks/{name}"
        version = "1.0.0"
        description = {json.dumps(task.skill)}
        authors = []
        keywords = ["nethack", "minihack", "{task.split}"]

        [metadata]
        task = "{task.name}"
        seed = {seed}
        split = "{task.split}"
        hint_level = {hint_level}
        env_id = "{task.env_id}"
        skill = {json.dumps(task.skill)}
        evidence = {json.dumps(task.evidence_text)}

        [verifier]
        timeout_sec = 120.0
        environment_mode = "separate"

        [agent]
        timeout_sec = 1800.0
        user = "player"

        [environment]
        {image_line}build_timeout_sec = 900.0
        cpus = 1
        memory_mb = 2048

        [environment.healthcheck]
        command = "/opt/nh/venv/bin/python -I -m nethack_tasks.daemon ensure"
        timeout_sec = 60.0
        retries = 3
        """)


def oracle_keys(task_name: str, seed: int) -> list[str]:
    env = TaskEnv(TASKS[task_name])
    env.reset(seed)
    agent = OracleAgent(seed)
    agent.start(env, 0, False)
    result = None
    while result is None or not result.done:
        for k in agent.act(env):
            result = env.step_key(k)
            if result.done:
                break
    if not result.passed:
        return []
    return env.log.keys


def write_task(out: Path, task_name: str, seed: int, hint_level: int,
               image_prefix: str | None = None, base: str | None = None) -> Path:
    task = TASKS[task_name]
    name = f"{task_name}-s{seed}" + (f"-h{hint_level}" if hint_level else "")
    d = out / name
    if d.exists():
        shutil.rmtree(d)
    (d / "environment" / "nethack_tasks").mkdir(parents=True)
    (d / "tests").mkdir()

    env = TaskEnv(task)
    budget = env.max_steps
    env.close()
    cfg = json.dumps({"task": task_name, "seed": seed}) + "\n"

    image = f"{image_prefix}{name}".lower() if image_prefix else None
    (d / "task.toml").write_text(task_toml(task, seed, hint_level, name, image))
    (d / "instruction.md").write_text(instruction(task, budget, hint_level))
    (d / "environment" / "Dockerfile").write_text(DOCKERFILE)
    (d / "environment" / "entrypoint.sh").write_text(ENTRYPOINT_SH)
    (d / "environment" / "nh.py").write_text(NH_PY)
    (d / "environment" / "config.json").write_text(cfg)
    for f in PKG_FILES:
        shutil.copy(PKG_DIR / f, d / "environment" / "nethack_tasks" / f)
    (d / "tests" / "test.sh").write_text(TEST_SH)
    (d / "tests" / "config.json").write_text(cfg)
    (d / "tests" / "test.sh").chmod(0o755)

    if task_name in ORACLE_TASKS and (keys := oracle_keys(task_name, seed)):
        (d / "solution").mkdir()
        args = " ".join(k if len(k) > 1 else f"'{k}'" for k in keys)
        solve = f"#!/bin/bash\n# Oracle: use the item, then walk over the lava.\nnh {args}\n"
        (d / "solution" / "solve.sh").write_text(solve)
        (d / "solution" / "solve.sh").chmod(0o755)

    if image:
        # Prebuilt image: Harbor then uses it for the agent AND the separate verifier.
        cmd = ["docker", "build", "-q", "-t", image, str(d / "environment")]
        if base:
            cmd[3:3] = ["--build-arg", f"BASE={base}"]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return d


def main() -> int:
    from .run import pick_tasks

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tasks", default="all")
    p.add_argument("--seeds", default="0:5", help="start:count")
    p.add_argument("--hint-level", type=int, default=0)
    p.add_argument("--out", type=Path, default=Path("harbor/tasks"))
    p.add_argument("--image-prefix", help="build each task image locally as <prefix><task>-s<seed> "
                   "and set it as docker_image in task.toml (e.g. nh-local/)")
    p.add_argument("--base", help="base image for --image-prefix builds (default python:3.13-slim)")
    a = p.parse_args()
    start, count = map(int, a.seeds.split(":"))
    a.out.mkdir(parents=True, exist_ok=True)
    for t in pick_tasks(a.tasks):
        for s in range(start, start + count):
            d = write_task(a.out, t, s, a.hint_level, a.image_prefix, a.base)
            print(d, "(+oracle)" if (d / "solution").exists() else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
