"""The game behind `nh`, the only way an agent plays inside a Harbor container.

  nh                 show the screen
  nh <key> [<key>..] press keys in order, then show the screen
  nh help            list the allowed keys

Security model (see harbor/README.md):
- The agent runs as user `player`. The game runs in a root daemon (daemon.py) behind a
  Unix socket; `nh` is a tiny client. The seed, the game code and the key log live in
  root-only paths, so the agent cannot read the seed, edit the log (no undo), or import
  NLE to rehearse moves in a private copy of the level.
- State = the key log. Each call replays the log from the seed (deterministic, <0.1 s),
  then applies the new keys. The verifier does the same replay in a separate container,
  so it trusts nothing from the agent's container except the list of keys pressed.
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

from .env import SPECIAL_KEYS, TaskEnv
from .tasks import get_task

CONFIG = Path(os.environ.get("NH_CONFIG", "/opt/nh/config.json"))
STATE = Path(os.environ.get("NH_STATE", "/var/lib/nh"))
KEYS_FILE = "keys.jsonl"

END_TEXT = {
    "TASK_SUCCESSFUL": "You reached the goal.",
    "DEATH": "You died.",
    "WATER": "You fell into the water.",
}


def parse_token(tok: str) -> str | None:
    """One CLI argument -> one key. Single characters, or the words ESC / ENTER."""
    if len(tok) == 1:
        return tok
    if tok.upper() in SPECIAL_KEYS:
        return tok.upper()
    return None


def load_keys(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def replay(task_name: str, seed: int, keys: list[str], version: int = 1):
    """Rebuild the game from the seed and the key log. Returns (env, last_result, n_used)."""
    env = TaskEnv(get_task(task_name, version))
    env.reset(seed)
    result, used = None, 0
    for k in keys:
        result = env.step_key(k)
        used += 1
        if result.done:
            break
    return env, result, used


def game_over_text(result) -> str:
    return END_TEXT.get(result.end_status, "The episode is over (out of key presses).")


def run_command(args: list[str]) -> tuple[int, str]:
    """Handle one `nh ...` call. Returns (exit code, text to print)."""
    cfg = json.loads(CONFIG.read_text())
    STATE.mkdir(parents=True, exist_ok=True)
    keys_path = STATE / KEYS_FILE

    with open(STATE / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        env, result, _ = replay(cfg["task"], cfg["seed"], load_keys(keys_path), cfg.get("version", 1))
        try:
            if args == ["help"]:
                return 0, ("Allowed keys (one per argument; write ESC and ENTER as words):\n"
                           + env.key_help())

            new = []
            for tok in args:
                k = parse_token(tok)
                if k is None:
                    return 2, (f"nh: {tok!r} is not one key. Pass one key per argument, "
                               "e.g. `nh l l j`. Nothing was sent.")
                new.append(k)

            if new and result is not None and result.done:
                return 1, (f"GAME OVER. {game_over_text(result)} No more keys are accepted.\n\n"
                           + env.render())

            env.note = ""  # show only notes from this command's keys, not the replayed ones
            with open(keys_path, "a") as f:
                for k in new:
                    result = env.step_key(k)
                    f.write(json.dumps(k) + "\n")
                    if result.done:
                        break

            text = env.render()
            if result is not None and result.done:
                text += f"\n\nGAME OVER. {game_over_text(result)}"
            return 0, text
        finally:
            env.close()


def main() -> int:
    """Direct, local use (no daemon): python -m nethack_tasks.engine <keys>."""
    import sys

    code, text = run_command(sys.argv[1:])
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
