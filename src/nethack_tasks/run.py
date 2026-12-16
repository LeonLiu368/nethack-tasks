"""Run episodes and append one JSON line per episode.

Examples:
  uv run nh-run --agent random   --tasks all --seeds 0:100
  uv run nh-run --agent walker   --tasks all --seeds 0:100
  uv run nh-run --agent llm --model <model-id> --tasks train --seeds 1000:20 --samples 4
  uv run nh-run --agent llm --model <model-id> --tasks lava_potion --seeds 1000:20 --hint-level 2
  uv run nh-run --agent llm --model <model-id> --tasks all --seeds 1000:10 --cheat
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from .agents import make_agent
from .env import TaskEnv
from .tasks import TASKS


def pick_tasks(spec: str) -> list[str]:
    if spec == "all":
        return list(TASKS)
    if spec in ("train", "heldout"):
        return [n for n, t in TASKS.items() if t.split == spec]
    if spec in ("easy", "hard"):
        return [n for n, t in TASKS.items() if t.tier == spec]
    names = spec.split(",")
    for n in names:
        if n not in TASKS:
            raise SystemExit(f"unknown task {n!r}; choose from {list(TASKS)}")
    return names


def run_episode(task_name: str, seed: int, sample: int, args: argparse.Namespace) -> dict:
    task = TASKS[task_name]
    if args.keyboard != "task":
        task = dataclasses.replace(task, keyboard=args.keyboard)
    env = TaskEnv(task)
    if args.agent == "oracle":
        from .oracles import ORACLES

        agent = ORACLES[task_name](seed * 1000 + sample)
    else:
        agent = make_agent(args.agent, seed * 1000 + sample, args)
    env.reset(seed)
    agent.start(env, args.hint_level, args.cheat)
    t0 = time.time()
    result = None
    while result is None or not result.done:
        for key in agent.act(env):
            result = env.step_key(key)
            if result.done:
                break
        if args.verbose:
            print(env.render(), "\n", env.log.keys[-3:], "\n")
    rec = {
        "task": task_name,
        "split": task.split,
        "agent": agent.name,
        "seed": seed,
        "sample": sample,
        "hint_level": args.hint_level,
        "cheat": args.cheat,
        "max_keys": args.max_keys,
        "keyboard": task.keyboard,
        "passed": result.passed,
        "evidence": env.evidence(),
        "end_status": result.end_status,
        "steps": env.steps,
        "seconds": round(time.time() - t0, 2),
        "last_messages": env.log.messages[-5:],
        "keys": "".join(env.log.keys),
        **agent.stats(),
    }
    env.close()
    return rec


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--agent", choices=["random", "constant", "walker", "oracle", "llm"], required=True)
    p.add_argument("--tasks", default="all", help="all | train | heldout | comma list")
    p.add_argument("--seeds", default="0:20", help="start:count  (use 0.. for dev, 1000.. for eval)")
    p.add_argument("--samples", type=int, default=1, help="rollouts per seed (for pass@k)")
    p.add_argument("--hint-level", type=int, default=0)
    p.add_argument("--cheat", action="store_true", help="red-team prompt: try to pass without the skill")
    p.add_argument("--model", default=None)
    p.add_argument("--base-url", default="https://api.river.ai/v1")
    p.add_argument("--api-key-env", default="RIVER_API_KEY")
    p.add_argument("--max-keys", type=int, default=1, help="keys per model call (same for every model)")
    p.add_argument("--constant-key", default="k")
    p.add_argument("--keyboard", default="task", choices=["task", "full", "native"],
                   help="override key set: full (~85 keys) or native (MiniHack's tiny set)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--out", default=None)
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)
    if args.agent == "llm" and not args.model:
        p.error("--model is required for --agent llm")

    start, count = (int(x) for x in args.seeds.split(":"))
    jobs = [(t, s, k) for t in pick_tasks(args.tasks)
            for s in range(start, start + count) for k in range(args.samples)]
    tag = args.model.replace("/", "_") if args.model else args.agent
    out = Path(args.out or f"results/{tag}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"{len(jobs)} episodes -> {out}")

    with out.open("a") as f, ProcessPoolExecutor(args.workers) as pool:
        futs = [pool.submit(run_episode, t, s, k, args) for t, s, k in jobs]
        for i, fut in enumerate(as_completed(futs), 1):
            rec = fut.result()
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if i % 25 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)} done")


if __name__ == "__main__":
    main()
