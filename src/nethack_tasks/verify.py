"""Harbor verifier: replay the agent's key log from the seed and score it.

Runs in a separate, fresh container. Inputs: tests/config.json (task + seed) and the
key log collected from the agent container. Writes /logs/verifier/reward.json:

  reward    1 only if pass AND evidence (the intended skill was used)
  pass      1 if the game reports the goal reached alive
  evidence  1 if the task's skill-evidence check fired (e.g. levitated over lava)
  steps     keys used

`pass=1, evidence=0` means the task was beaten some other way: a task bug to look at,
not model skill. It earns reward 0 so RL cannot learn the loophole.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .engine import load_keys, replay


def score(task: str, seed: int, keys: list[str], version: int = 1) -> dict:
    env, result, used = replay(task, seed, keys, version)
    passed = bool(result and result.passed)
    evidence = bool(env.evidence()) if env.task.evidence is not None else passed
    return {
        "reward": float(passed and evidence),
        "pass": float(passed),
        "evidence": float(evidence),
        "steps": float(used),
    }, {
        "task": task,
        "seed": seed,
        "version": version,
        "end_status": result.end_status if result else "NO_KEYS",
        "keys": keys[:used],
        "evidence_check": env.task.evidence_text,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--config", type=Path, default=Path("/tests/config.json"))
    p.add_argument("--keys", type=Path, default=Path("/var/lib/nh/keys.jsonl"))
    p.add_argument("--out", type=Path, default=Path("/logs/verifier"))
    a = p.parse_args()
    cfg = json.loads(a.config.read_text())
    rewards, details = score(cfg["task"], cfg["seed"], load_keys(a.keys), cfg.get("version", 1))
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "reward.json").write_text(json.dumps(rewards))
    (a.out / "details.json").write_text(json.dumps(details, indent=1))
    print(json.dumps(rewards), details["end_status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
