"""Scripted oracles: one per task. They prove each task is solvable on a seed and that its
evidence check fires. They may read the map arrays directly (task-author tools, not agents).

  lava_potion / lava_ring  use the item, then walk over the lava      (agents.OracleAgent)
  key_door                 walk to the key, pick it up, apply it at the door, go to '>'
  corridor_battle          stand in the corridor, let monsters come one at a time, kill them
  river_boulder            push a boulder in a straight line into the water, cross, explore

`solve(task, seed)` retries with different random tie-breaks and returns a winning key
list (pass AND evidence), or None.
"""

from __future__ import annotations

import random
from collections import deque

import numpy as np
from nle import nethack as nh

from .env import TaskEnv
from .tasks import TASKS

DIRS = {(-1, 0): "k", (1, 0): "j", (0, -1): "h", (0, 1): "l",
        (-1, -1): "y", (-1, 1): "u", (1, -1): "b", (1, 1): "n"}
ORTHO = [(-1, 0), (1, 0), (0, -1), (0, 1)]
FLOOR = set(".<>#{(%!=?+$*\"_[)")  # walkable glyph chars ('+' spellbook vs door: see doors)


class Planner:
    """Shared helpers: position, BFS with NetHack's 'no diagonal moves through doors' rule."""

    name = "oracle"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)
        self.attempt = 0
        self.queue: list[str] = []
        self.doors: set[tuple[int, int]] = set()  # door squares seen so far (open/closed)

    def start(self, env: TaskEnv, hint_level: int = 0, cheat: bool = False) -> None:
        pass

    def stats(self) -> dict:
        return {}

    # ---- state ----
    def pos(self, env):
        b = env.obs["blstats"]
        return int(b[nh.NLE_BL_Y]), int(b[nh.NLE_BL_X])

    def chars(self, env):
        return env.obs["chars"]

    def find(self, env, ch: str):
        return [tuple(map(int, p)) for p in np.argwhere(self.chars(env) == ord(ch))]

    def screen_text(self, env) -> str:
        return bytes(env.obs["tty_chars"].reshape(-1)).decode("latin1")

    def note_doors(self, env):
        # Closed doors show as '+'; open doors as '|'/'-' with a door glyph. Track by glyph.
        glyphs = env.obs.get("glyphs")
        ch = self.chars(env)
        for r, c in np.argwhere(ch == ord("+")):
            self.doors.add((int(r), int(c)))
        if glyphs is not None:
            pass

    # ---- movement ----
    def passable(self, env, r, c) -> bool:
        ch = chr(self.chars(env)[r, c])
        return ch in FLOOR or (r, c) in self.doors

    def bfs(self, env, goals, passable=None, avoid_monsters=False):
        """Shortest path from @ to any goal cell. Returns list of (dr, dc) moves, or None."""
        passable = passable or self.passable
        ch = self.chars(env)
        H, W = ch.shape
        start = self.pos(env)
        goals = set(goals)
        prev = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            if cur in goals:
                path = []
                while prev[cur] is not None:
                    p = prev[cur]
                    path.append((cur[0] - p[0], cur[1] - p[1]))
                    cur = p
                return path[::-1]
            dirs = list(DIRS)
            self.rng.shuffle(dirs)
            for dr, dc in dirs:
                nr, nc = cur[0] + dr, cur[1] + dc
                if not (0 <= nr < H and 0 <= nc < W) or (nr, nc) in prev:
                    continue
                diag = dr and dc
                if diag and (cur in self.doors or (nr, nc) in self.doors):
                    continue  # NetHack: no diagonal moves into or out of a doorway
                monster = chr(ch[nr, nc]).isalpha()
                if (nr, nc) in goals or passable(env, nr, nc) or (monster and not avoid_monsters):
                    prev[(nr, nc)] = cur
                    q.append((nr, nc))
        return None

    def step_toward(self, env, goals, **kw):
        path = self.bfs(env, goals, **kw)
        if not path:
            return None
        return DIRS[path[0]]

    def frontier(self, env):
        """Walkable known cells next to unknown space: places worth exploring."""
        ch = self.chars(env)
        H, W = ch.shape
        out = []
        for r, c in np.argwhere(np.isin(ch, [ord(x) for x in ".#"])):
            r, c = int(r), int(c)
            for dr, dc in DIRS:
                nr, nc = r + dr, c + dc
                if 0 <= nr < H and 0 <= nc < W and ch[nr, nc] == ord(" "):
                    out.append((r, c))
                    break
        return out

    # ---- loop ----
    def act(self, env):
        if "--More--" in self.screen_text(env):
            return ["ENTER"]
        if self.queue:
            return [self.queue.pop(0)]
        k = self.plan(env)
        return [k] if isinstance(k, str) else (k or [self.rng.choice("kjhlyubn")])

    def plan(self, env):
        raise NotImplementedError


class KeyDoorOracle(Planner):
    """Get the key ('('), stand orthogonally next to the door, press 'a', go to '>'."""

    def plan(self, env):
        self.note_doors(env)
        have_key = any("key" in s for s in env.inventory())
        here = self.pos(env)
        stairs = self.find(env, ">")
        if stairs:
            k = self.step_toward(env, stairs)
            if k:
                return k
        if not have_key:
            self.key_spots = getattr(self, "key_spots", set()) | set(self.find(env, "("))
            if here in self.key_spots:
                self.key_spots.discard(here)
                return ","
            if self.key_spots:
                k = self.step_toward(env, self.key_spots)
                if k:
                    return k
        closed = self.find(env, "+")
        if have_key and closed:
            adj = {(r + dr, c + dc) for r, c in closed for dr, dc in ORTHO}
            adj = {p for p in adj if (p == here or self.passable(env, *p)) and p not in self.doors}
            if here in adj:
                return "a"
            k = self.step_toward(env, adj)
            if k:
                return k
        # Door open or unknown: explore.
        k = self.step_toward(env, self.frontier(env))
        return k or self.rng.choice("kjhl")


class CorridorOracle(Planner):
    """Hold a corridor square so only one monster can reach you; kill each as it arrives."""

    def start(self, env, hint_level=0, cheat=False):
        self.post = None
        self.quiet = 0
        self.turn = 0

    def adjacent_monsters(self, env):
        ch = self.chars(env)
        r, c = self.pos(env)
        out = []
        for (dr, dc), k in DIRS.items():
            nr, nc = r + dr, c + dc
            if 0 <= nr < ch.shape[0] and 0 <= nc < ch.shape[1] and chr(ch[nr, nc]).isalpha():
                out.append(k)
        return out

    def plan(self, env):
        self.turn += 1
        adj = self.adjacent_monsters(env)
        if adj:
            self.quiet = 0
            return ["F", self.rng.choice(adj)]
        if self.post is None:
            corridor = self.find(env, "#")
            if corridor:
                # The corridor square closest to our start: monsters must queue behind it.
                r, c = self.pos(env)
                corridor.sort(key=lambda p: abs(p[0] - r) + abs(p[1] - c))
                self.post = corridor[min(1, len(corridor) - 1)]
        monsters = [tuple(map(int, p)) for p in np.argwhere(
            np.vectorize(lambda x: chr(x).isalpha())(self.chars(env)))]
        monsters = [m for m in monsters if m != self.pos(env)]
        stairs = self.find(env, ">")
        if not monsters and stairs:
            k = self.step_toward(env, stairs)
            if k:
                return k
        if self.post and self.pos(env) != self.post:
            k = self.step_toward(env, [self.post], avoid_monsters=True)
            if k:
                return k
        self.quiet += 1
        if self.quiet > 25 and monsters:
            # Nobody is coming: step toward them to wake them, then retreat next turn.
            self.quiet = 0
            k = self.step_toward(env, monsters)
            if k:
                return k
        return "s"


class RiverOracle(Planner):
    """Push a boulder in a straight line into the water, cross on it, find '>'.

    Boulders block line of sight, so the squares behind them are often unknown (' ').
    A push line may cross those; pushes that fail are blacklisted.
    """

    PUSH_DIRS = [(0, 1), (-1, 1), (1, 1), (-1, 0), (1, 0), (0, -1), (-1, -1), (1, -1)]
    FAIL = ("in vain", "perhaps that's why", "you try to move", "won't fit", "there is a")

    def start(self, env, hint_level=0, cheat=False):
        # Two strategies, alternated across retries: 0 = lookahead (fill the square that most
        # shortens the crossing), 1 = greedy (any push that lands in water).
        self.mode = self.attempt % 2
        self.target = None
        self.pushing = None  # (dir, pushes left, (boulder, dir))
        self.bad: set = set()

    def passable(self, env, r, c):
        ch = chr(self.chars(env)[r, c])
        return ch in FLOOR and ch != "}"

    def push_plans(self, env):
        ch = self.chars(env)
        H, W = ch.shape
        plans = []
        for br, bc in self.find(env, "`"):
            for dr, dc in self.PUSH_DIRS:
                if ((br, bc), (dr, dc)) in self.bad:
                    continue
                stand = (br - dr, bc - dc)
                if not (0 <= stand[0] < H and 0 <= stand[1] < W):
                    continue
                if stand != self.pos(env) and not self.passable(env, *stand):
                    continue
                k, unknown, r, c = 0, 0, br, bc
                while True:
                    r, c = r + dr, c + dc
                    k += 1
                    if not (0 <= r < H and 0 <= c < W) or k > 25:
                        break
                    x = chr(ch[r, c])
                    if x == "}":
                        plans.append((k, unknown, stand, (dr, dc), (br, bc), (r, c)))
                        break
                    if x == " ":
                        unknown += 1
                    elif x != ".":
                        break
        return plans

    def crossing_water(self, env, filled=frozenset()):
        return self.crossing(env, filled)[1]

    def crossing(self, env, filled=frozenset()):
        """(cost, first water square) of the cheapest crossing; water costs 10 (one boulder).
        `filled` = water squares to treat as already filled (lookahead)."""
        import heapq

        ch = self.chars(env)
        H, W = ch.shape
        water = self.find(env, "}")
        if not water:
            return 0.0, None
        far = max(c for _, c in water)
        near = min(c for _, c in water)
        known = np.argwhere(ch != ord(" "))
        rmin, rmax = int(known[:, 0].min()), int(known[:, 0].max())
        start = self.pos(env)
        dist = {start: 0.0}
        prev = {start: None}
        heap = [(0.0, start)]
        goal = None
        while heap:
            d, cur = heapq.heappop(heap)
            if d > dist.get(cur, 1e9):
                continue
            x = chr(ch[cur])
            if cur != start and cur[1] > far and x in ". ":
                goal = cur
                break
            for dr, dc in DIRS:
                n = (cur[0] + dr, cur[1] + dc)
                if not (0 <= n[0] < H and 0 <= n[1] < W):
                    continue
                y = "." if n in filled else chr(ch[n])
                if y == " " and not (rmin <= n[0] <= rmax and n[1] >= near):
                    continue  # unknown space off the map is probably rock: don't route there
                if n in filled:
                    step = 1.0
                else:
                    step = {"}": 10.0, " ": 5.0}.get(y, 1.0 if self.passable(env, *n) else None)
                if step is None:
                    continue
                if dist.get(n, 1e9) > d + step:
                    dist[n], prev[n] = d + step, cur
                    heapq.heappush(heap, (d + step, n))
        if goal is None:
            return 1e9, None
        node, first = goal, None
        while node is not None:
            if chr(ch[node]) == "}" and node not in filled:
                first = node
            node = prev[node]
        return dist[goal], first

    def plan(self, env):
        here = self.pos(env)
        if self.pushing:
            d, left, tag = self.pushing
            msg = env._message().lower()
            if any(f in msg for f in self.FAIL):
                self.bad.add(tag)
                self.pushing = None
            elif "into the water" in msg or left <= 0:
                self.pushing = None
                self.target = None
            else:
                self.pushing = (d, left - 1, tag)
                return DIRS[d]

        stairs = self.find(env, ">")
        if stairs:
            k = self.step_toward(env, stairs)
            if k:
                return k

        water = self.find(env, "}")
        front = self.frontier(env)
        if water:
            far = max(c for _, c in water)
            east = [p for p in front if p[1] >= far]
            if east:
                k = self.step_toward(env, east)
                if k:
                    return k

        plans = self.push_plans(env)
        now, _ = self.crossing(env)
        gain = {}
        for p in plans:
            if now >= 1e9 or self.mode == 1:  # no crossing visible yet / greedy mode
                gain[p[5]] = 0.5
            else:
                gain.setdefault(p[5], now - self.crossing(env, frozenset([p[5]]))[0])
        best, best_cost = None, None
        for k, unknown, stand, d, boulder, land in plans:
            if gain[land] <= 0:
                continue  # filling this square does not shorten any crossing: save the boulder
            path = [] if stand == here else self.bfs(env, [stand])
            if path is None:
                continue
            cost = -10 * gain[land] + len(path) + k + 4 * unknown + self.rng.random()
            if best_cost is None or cost < best_cost:
                best, best_cost = (k, stand, d, boulder, path), cost
        if best:
            k, stand, d, boulder, path = best
            if path:
                return DIRS[path[0]]
            self.pushing = (d, k - 1, (boulder, d))
            return DIRS[d]

        # Explore: commit to one frontier target until reached or gone.
        if self.target is None or self.target == here or self.target not in set(front):
            self.target = self.rng.choice(front) if front else None
        if self.target:
            k = self.step_toward(env, [self.target])
            if k:
                return k
        self.target = None
        return self.rng.choice("kjhlyubn")


def lava_oracle(seed):
    from .agents import OracleAgent

    return OracleAgent(seed)


ORACLES = {
    "lava_potion": lava_oracle,
    "lava_ring": lava_oracle,
    "key_door": KeyDoorOracle,
    "corridor_battle": CorridorOracle,
    "river_boulder": RiverOracle,
}


def play(task: str, seed: int, attempt: int = 0, verbose: bool = False):
    env = TaskEnv(TASKS[task])
    env.reset(seed)
    agent = ORACLES[task](seed * 100 + attempt)
    agent.attempt = attempt
    agent.start(env, 0, False)
    result = None
    while result is None or not result.done:
        for k in agent.act(env):
            result = env.step_key(k)
            if verbose:
                print(k, env._message())
            if result.done:
                break
    ok = bool(result.passed and env.evidence())
    keys = list(env.log.keys)
    env.close()
    return ok, keys, result


def solve(task: str, seed: int, attempts: int = 8):
    for a in range(attempts):
        ok, keys, _ = play(task, seed, a)
        if ok:
            return keys
    return None


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Oracle solve rate per task.")
    p.add_argument("--tasks", default="all")
    p.add_argument("--seeds", default="0:20")
    p.add_argument("--attempts", type=int, default=5)
    a = p.parse_args()
    start, count = map(int, a.seeds.split(":"))
    names = list(TASKS) if a.tasks == "all" else a.tasks.split(",")
    for t in names:
        wins = [s for s in range(start, start + count) if solve(t, s, a.attempts)]
        print(f"{t:16s} {len(wins)}/{count}  failed seeds: "
              f"{sorted(set(range(start, start + count)) - set(wins))[:15]}")
