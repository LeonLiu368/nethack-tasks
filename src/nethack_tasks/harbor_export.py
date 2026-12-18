"""Export the tasks in tasks.py as Harbor task folders (one folder per task x seed).

  uv run nh-harbor --tasks all --seeds 0:5 --out harbor/tasks
  uv run nh-harbor --tasks lava_potion --seeds 0:3 --hint-level 1 --out harbor/tasks-h1

tasks.py stays the single source of truth. Each folder:

  task.toml              metadata, agent runs as `player`, separate verifier, key-log artifact
  instruction.md         goal + how to use `nh` (+ hints if --hint-level > 0)
  environment/           Dockerfile, the game package, seed (root-only in the image)
  tests/                 test.sh + config.json (task, seed) -> replay + reward.json
  solution/solve.sh      oracle key sequence (oracles.py); only oracle-solved seeds are exported
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import textwrap
from pathlib import Path

import shlex

from .oracles import solve as oracle_solve
from .env import TaskEnv
from .tasks import LATEST_VERSION, REAL_SKILLS, get_task, skill_bans

PKG_DIR = Path(__file__).parent
# Copied into each image: the engine and verifier only need these.
PKG_FILES = ["__init__.py", "env.py", "tasks.py", "engine.py", "daemon.py", "verify.py"]

# BASE lets a local test reuse a prebuilt image (see harbor/README.md). Default: plain Python.
DOCKERFILE = """\
ARG BASE=python:3.13-slim
FROM ${BASE}

# tmux: Harbor's terminus-2 agent drives the shell through it (skipped if the base has it).
RUN command -v tmux >/dev/null || (apt-get update \\
 && apt-get install -y --no-install-recommends tmux && rm -rf /var/lib/apt/lists/*)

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


def instruction(task, budget: int, hint_level: int, version: int = 1, max_turns: int = 700,
                ban: bool = False) -> str:
    hints = task.hints[:hint_level]
    hint_md = ("\n## Hints\n" + "\n".join(f"- {h}" for h in hints) + "\n") if hints else ""
    if ban:  # skill-ban control: still try to win, but without the skills the task tests
        hint_md += ("\n## Restriction\nStill try to reach the goal, but you must not use these "
                    "approaches, even if they would help:\n" + "\n".join(f"- {b}" for b in skill_bans(task.name)) + "\n")
    # v2: quote shell-special keys (v1 agents lost turns to `nh ;` and `nh <`), and state the
    # agent turn limit, which the harness enforces (terminus-2 max_turns).
    quote = ("" if version < 2 else
             "\n  Put every key that is not a letter or digit in single quotes, or the shell may eat it:\n"
             "  `nh ';'`, `nh '<'`, `nh '#'`, `nh ','`. The quote key itself: `nh \"'\"`.")
    turns = ("" if version < 2 else
             f"\n- You have {max_turns} turns. A turn is one reply from you, however many commands it runs.\n"
             "  After the last turn you are stopped, even if key presses are left.")
    # v3: game prompts reach the agent (answer_prompts), including text prompts.
    text = ("" if version < 3 else
            "\n  If it asks for text, send the letters one per argument, then ENTER: `nh h e l l o ENTER`.\n"
            "  A menu (it ends with `(end)`) waits for you: pick lines by their letter, then ENTER.\n"
            "  ESC cancels a question or closes a menu.")
    ends = ("The episode ends when you reach the goal, die, or run out of key presses." if version < 2 else
            "The episode ends when you reach the goal, die, run out of key presses, or run out of turns.")
    return f"""# NetHack

A game of NetHack is running on this machine. You play it only with the `nh` command.

## Goal
{task.goal_text}

## How to play
- `nh` shows the screen, the last game message and your inventory.
- `nh <key> [<key> ...]` presses keys in order, then shows the screen.
  One key per argument. Example: `nh l l j` moves east, east, south.
  Write ESC and ENTER as words: `nh ESC`.{quote}
- `nh help` lists every allowed key.
- When the game asks a question (for example `What do you want to eat? [g or ?*]`,
  `In what direction?`, `[yn]`), answer with the next key.{text}

{LEGEND}

## Rules
- You have {budget} key presses in total. Keys the game does not accept still count.{turns}
- There is no undo, and the game cannot be restarted.
- {ends}
{hint_md}"""


def task_toml(task, seed: int, hint_level: int, name: str, image: str | None = None,
              version: int = 1, max_turns: int | None = None, budget: int | None = None,
              ban: bool = False) -> str:
    image_line = f'docker_image = "{image}"\n        ' if image else ""
    turns_line = f"\n        max_turns = {max_turns}" if max_turns is not None else ""
    return textwrap.dedent(f"""\
        schema_version = "1.4"
        artifacts = ["/var/lib/nh/keys.jsonl"]

        [task]
        name = "nethack-tasks/{name}"
        version = "{version}.0.0"
        description = {json.dumps(task.skill)}
        authors = []
        keywords = ["nethack", "minihack", "{task.split}", "{task.tier}"]

        [metadata]
        task = "{task.name}"
        seed = {seed}
        split = "{task.split}"
        tier = "{task.tier}"
        difficulty = "{task.tier}"
        skills = {json.dumps(list(REAL_SKILLS[task.name]))}
        hint_level = {hint_level}
        task_version = {version}
        skill_ban = {str(ban).lower()}
        key_budget = {budget}{turns_line}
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


def write_task(out: Path, task_name: str, seed: int, hint_level: int,
               image_prefix: str | None = None, base: str | None = None,
               solution: list[str] | None = None, version: int = 1, max_turns: int = 700,
               ban: bool = False) -> Path:
    task = get_task(task_name, version)
    name = f"{task_name}-s{seed}" + (f"-h{hint_level}" if hint_level else "") + ("-ban" if ban else "")
    d = out / name
    if d.exists():
        shutil.rmtree(d)
    (d / "environment" / "nethack_tasks").mkdir(parents=True)
    (d / "tests").mkdir()

    env = TaskEnv(task)
    budget = env.max_steps
    env.close()
    cfg = json.dumps({"task": task_name, "seed": seed, "version": version}) + "\n"

    image = f"{image_prefix}{name}".lower() if image_prefix else None
    (d / "task.toml").write_text(task_toml(task, seed, hint_level, name, image, version,
                                            max_turns if version >= 2 else None, budget, ban))
    (d / "instruction.md").write_text(instruction(task, budget, hint_level, version, max_turns, ban))
    (d / "environment" / "Dockerfile").write_text(DOCKERFILE)
    (d / "environment" / "entrypoint.sh").write_text(ENTRYPOINT_SH)
    (d / "environment" / "nh.py").write_text(NH_PY)
    (d / "environment" / "config.json").write_text(cfg)
    for f in PKG_FILES:
        shutil.copy(PKG_DIR / f, d / "environment" / "nethack_tasks" / f)
    (d / "tests" / "test.sh").write_text(TEST_SH)
    (d / "tests" / "config.json").write_text(cfg)
    (d / "tests" / "test.sh").chmod(0o755)

    if solution:
        (d / "solution").mkdir()
        # The daemon takes at most 500 keys per `nh` call (daemon.py): send 200 at a time.
        calls = "".join(f"nh {' '.join(shlex.quote(k) for k in solution[i:i + 200])} >/dev/null\n"
                        for i in range(0, len(solution), 200))
        solve = ("#!/bin/bash\n# Oracle key sequence (oracles.py), replayed through nh.\n"
                 f"{calls}nh\n")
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
    p.add_argument("--task-version", type=int, default=LATEST_VERSION,
                   help="1 = original tasks; 2 = bigger river budget, matched corridor hint, "
                   "turn limit and key quoting in the instruction (tasks.py V2_CHANGES)")
    p.add_argument("--max-turns", type=int, default=700,
                   help="agent turn limit written into v2 instructions; run with the same value")
    p.add_argument("--ban", action="store_true",
                   help="skill-ban control: tell the agent not to use the skills the task tests")
    p.add_argument("--keep-unsolved", action="store_true",
                   help="also export seeds the oracle cannot solve (default: skip them)")
    a = p.parse_args()
    start, count = map(int, a.seeds.split(":"))
    a.out.mkdir(parents=True, exist_ok=True)
    report = {}
    for t in pick_tasks(a.tasks):
        kept, tried, s = 0, 0, start
        # "Verified solvable": keep only seeds the oracle beats (pass AND evidence).
        while kept < count and tried < count * 5:
            tried += 1
            keys = oracle_solve(t, s, version=a.task_version)
            if keys or a.keep_unsolved:
                d = write_task(a.out, t, s, a.hint_level, a.image_prefix, a.base, keys,
                               a.task_version, a.max_turns, a.ban)
                kept += 1
                print(d, "(+oracle)" if keys else "(no oracle solution)")
            s += 1
        report[t] = {"kept": kept, "tried": tried}
    print("seeds kept / tried (oracle-verified):",
          {t: f"{r['kept']}/{r['tried']}" for t, r in report.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
