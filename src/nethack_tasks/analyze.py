"""Summarize results/*.jsonl: pass rate (95% Wilson CI), passes without skill evidence, pass@k.

  uv run nh-analyze results/*.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from math import comb


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k (Chen et al. 2021) for one seed with n samples, c passes."""
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("files", nargs="+")
    args = p.parse_args(argv)

    rows = []
    for fn in args.files:
        with open(fn) as f:
            rows += [json.loads(line) for line in f if line.strip()]

    groups = defaultdict(list)
    for r in rows:
        cond = (f"h{r['hint_level']}" + ("+cheat" if r["cheat"] else "")
                + ("+native" if r.get("keyboard") == "native" else ""))
        groups[(r["agent"], cond, r["split"], r["task"])].append(r)

    print(f"{'agent':28} {'cond':9} {'task':14} {'n':>4} {'pass':>6} {'95% CI':>13} "
          f"{'no-evid':>7} {'steps':>6}")
    for (agent, cond, split, task), rs in sorted(groups.items()):
        n = len(rs)
        k = sum(r["passed"] for r in rs)
        lo, hi = wilson(k, n)
        no_ev = sum(1 for r in rs if r["passed"] and r["evidence"] is False)
        steps = sum(r["steps"] for r in rs) / n
        name = task + ("*" if split == "heldout" else "")
        print(f"{agent[:28]:28} {cond:9} {name:14} {n:4d} {k / n:6.0%} "
              f"[{lo:4.0%},{hi:4.0%}] {no_ev:7d} {steps:6.0f}")
    print("\n* = held-out task.  no-evid = passes where the intended skill was NOT observed "
          "(should be 0; if not, the task can be beaten another way).")

    # pass@k, only where there are several samples per seed
    by_seed = defaultdict(list)
    for r in rows:
        if not r["cheat"] and r.get("keyboard") != "native":
            by_seed[(r["agent"], r["hint_level"], r["task"], r["seed"])].append(r["passed"])
            # NOTE: only meaningful for --samples > 1 runs; controls use 1 sample per seed
    curves = defaultdict(lambda: defaultdict(list))
    for (agent, h, task, _seed), ps in by_seed.items():
        n, c = len(ps), sum(ps)
        if n < 2:
            continue
        for k in range(1, n + 1):
            curves[(agent, h, task)][k].append(pass_at_k(n, c, k))
    if curves:
        print("\npass@k (mean over seeds) -- rising curve = more rollouts help = RL signal exists")
        for (agent, h, task), ks in sorted(curves.items()):
            pts = "  ".join(f"@{k}:{sum(v) / len(v):.0%}" for k, v in sorted(ks.items()))
            print(f"  {agent[:28]:28} h{h} {task:14} {pts}")


if __name__ == "__main__":
    main()
