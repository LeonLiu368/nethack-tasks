"""Scripted oracles: one per task. They prove each task is solvable on a seed and that its
evidence check fires. They may read the map arrays directly (task-author tools, not agents).

  lava_potion / lava_ring    use the item, then walk over the lava       (agents.OracleAgent)
  lava_hard                  pick up the random item; levitate, or freeze the lava with cold
  key_door / key_door_hard   walk to the key, pick it up, apply it at the door, go to '>'
                             (dark rooms: explore through open doors too)
  corridor_battle(_hard)     stand in the corridor, let monsters come one at a time, kill them
                             (dark: wait, then explore squares not yet visited)
  river_boulder(_hard)       Sokoban-style search: push boulders, one at a time, to fill the
                             squares of the cheapest crossing in order (one lane), then cross

`solve(task, seed)` retries with different random tie-breaks and returns a winning key
list (pass AND evidence), or None.
"""

from __future__ import annotations

import random
from collections import deque

import numpy as np
from nle import nethack as nh

from .env import TaskEnv
from .tasks import TASKS, get_task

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

    def frontier(self, env, sources=".#"):
        """Walkable known cells next to unknown space: places worth exploring."""
        ch = self.chars(env)
        H, W = ch.shape
        out = []
        cells = [tuple(map(int, p)) for p in np.argwhere(np.isin(ch, [ord(x) for x in sources]))]
        # Open doors too: behind one there may be a dark room we have not seen into yet.
        cells += [d for d in self.doors if ch[d] != ord("+")]
        for r, c in cells:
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
        self.visited: set = set()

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
        self.visited.add(self.pos(env))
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
        if not monsters and not stairs:
            # Dark level: nothing in sight. Hold a few turns so awake monsters come to us one
            # at a time, then explore squares we have not stood on (corridor squares always
            # border unknown rock, so plain "next to unknown" would never run out).
            self.quiet += 1
            if self.quiet > 8:
                self.post = None
                todo = [p for p in self.frontier(env, sources=FLOOR - {"+"}) if p not in self.visited]
                k = self.step_toward(env, todo)
                if k:
                    return k
            return "s"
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
    # River width if known (task-author knowledge). None: treat unseen squares past the water
    # as probably land. Set: unseen squares inside the band are probably water, so the
    # lookahead builds one lane across instead of filling the first column in many rows.
    WIDTH: int | None = None
    FAIL = ("in vain", "perhaps that's why", "you try to move", "won't fit", "there is a")

    def start(self, env, hint_level=0, cheat=False):
        # Two strategies, alternated across retries: 0 = lookahead (fill the square that most
        # shortens the crossing), 1 = greedy (any push that lands in water).
        self.mode = self.attempt % 2
        self.target = None
        self.pushing = None  # (dir, pushes left, (boulder, dir))
        self.committed = None  # (boulder, dir) of the push we are walking to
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
            goal_col = far + 1 if self.WIDTH is None else near + self.WIDTH
            if cur != start and cur[1] >= goal_col and x in ". ":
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
                    unk = 10.0 if self.WIDTH and n[1] < near + self.WIDTH else 5.0
                    step = {"}": 10.0, " ": unk}.get(y, 1.0 if self.passable(env, *n) else None)
                if step is None:
                    continue
                if dist.get(n, 1e9) > d + step:
                    dist[n], prev[n] = d + step, cur
                    heapq.heappush(heap, (d + step, n))
        if goal is None:
            return 1e9, None
        node, first = goal, None
        cells = []
        while node is not None:
            x = chr(ch[node])
            in_band = self.WIDTH and x == " " and near <= node[1] < near + self.WIDTH
            if (x == "}" or in_band) and node not in filled:
                first = node
                cells.append(node)
            node = prev[node]
        self.path_cells = cells[::-1]  # water/unknown squares on the crossing, near side first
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
            if (boulder, d) == self.committed:
                cost -= 1e6  # keep the plan we chose until it is done or impossible
            if best_cost is None or cost < best_cost:
                best, best_cost = (k, stand, d, boulder, path), cost
        if best:
            k, stand, d, boulder, path = best
            self.committed = (boulder, d)
            if path:
                return DIRS[path[0]]
            self.pushing = (d, k - 1, (boulder, d))
            self.committed = None
            return DIRS[d]
        self.committed = None

        # Explore: commit to one frontier target until reached or gone.
        if self.target is None or self.target == here or self.target not in set(front):
            self.target = self.rng.choice(front) if front else None
        if self.target:
            k = self.step_toward(env, [self.target])
            if k:
                return k
        self.target = None
        return self.rng.choice("kjhlyubn")


class WideRiverOracle(RiverOracle):
    """River-v0: the river is three squares wide, so a crossing needs a lane of 3 boulders.

    Straight pushes are not enough: boulders must first be lined up. For each boulder we
    search over push sequences (Sokoban style, one boulder at a time) for one that drops it
    into the water square that most shortens the crossing, then do the first push and replan.
    """

    WIDTH = 3

    def start(self, env, hint_level=0, cheat=False):
        super().start(env, hint_level, cheat)
        self.goal = None  # (boulder position, target water square)

    def boulder_route(self, env, boulder, targets):
        """Shortest push sequence moving `boulder` into one of `targets` (water squares).
        Returns (first stand cell, first push dir, n pushes) or None."""
        ch = self.chars(env)
        H, W = ch.shape
        here = self.pos(env)

        start = boulder

        def free(r, c, b):
            if not (0 <= r < H and 0 <= c < W) or (r, c) == b:
                return False
            if (r, c) in (here, start):  # the boulder has moved off its start square
                return True
            return chr(ch[r, c]) in FLOOR and chr(ch[r, c]) != "}"

        prev = {start: None}
        q = deque([start])
        while q:
            b = q.popleft()
            for d in self.PUSH_DIRS:
                stand = (b[0] - d[0], b[1] - d[1])
                nb = (b[0] + d[0], b[1] + d[1])
                if not free(*stand, b) or not (0 <= nb[0] < H and 0 <= nb[1] < W):
                    continue
                if b == start and stand != here and self.bfs(env, [stand]) is None:
                    continue  # cannot get behind it now
                x = chr(ch[nb])
                if nb in targets:
                    node, step = b, (stand, d)
                    n = 1
                    while prev[node] is not None:
                        node, step = prev[node][0], prev[node][1]
                        n += 1
                    return step[0], step[1], n
                if (x in ".<" ) and nb not in prev and ((start, d) not in self.bad):
                    prev[nb] = (b, (stand, d))
                    q.append(nb)
        return None

    def plan(self, env):
        here = self.pos(env)
        if self.pushing:
            tag = self.pushing[2]
            msg = env._message().lower()
            self.pushing = None
            if any(f in msg for f in self.FAIL):
                self.bad.add(tag)
        stairs = self.find(env, ">")
        if stairs:
            k = self.step_toward(env, stairs)
            if k:
                return k
        water = self.find(env, "}")
        front = self.frontier(env)
        if water:
            near = min(c for _, c in water)
            east = [p for p in front if p[1] >= near + self.WIDTH]
            if east:
                k = self.step_toward(env, east)
                if k:
                    return k
        # Keep working on the (boulder, target) we chose until it lands or becomes impossible;
        # re-choosing every turn makes the player oscillate.
        if self.goal is not None:
            b, target = self.goal
            ch = self.chars(env)
            r = None
            if chr(ch[b]) == "`" and chr(ch[target]) in "} ":
                r = self.boulder_route(env, b, {target})
            if r is not None:
                stand, d, _ = r
                if stand != here:
                    path = self.bfs(env, [stand])
                    if path:
                        return DIRS[path[0]]
                else:
                    self.pushing = (d, 0, (b, d))
                    self.goal = ((b[0] + d[0], b[1] + d[1]), target)
                    return DIRS[d]
            self.goal = None
        _, first = self.crossing(env)
        if first is not None:
            # Fill the squares of the cheapest crossing in order, near side first: this builds
            # one lane (filled squares cost 1, so the next crossing reuses them).
            for target in self.path_cells[:3]:
                best = None
                for b in self.find(env, "`"):
                    r = self.boulder_route(env, b, {target})
                    if r is None:
                        continue
                    stand, d, n = r
                    path = [] if stand == here else self.bfs(env, [stand])
                    if path is None:
                        continue
                    cost = n + len(path) + self.rng.random()
                    if best is None or cost < best[0]:
                        best = (cost, stand, d, b, path)
                if best:
                    _, stand, d, b, path = best
                    self.goal = (b, target)
                    if path:
                        return DIRS[path[0]]
                    self.pushing = (d, 0, (b, d))
                    self.goal = ((b[0] + d[0], b[1] + d[1]), target)
                    return DIRS[d]
        # Nothing to push toward: explore.
        if self.target is None or self.target == here or self.target not in set(front):
            self.target = self.rng.choice(front) if front else None
        if self.target:
            k = self.step_toward(env, [self.target])
            if k:
                return k
        self.target = None
        return self.rng.choice("kjhlyubn")


class NarrowRiverOracle(WideRiverOracle):
    """River-Narrow: same planner, two squares wide."""

    WIDTH = 2


class LavaFullOracle(Planner):
    """LavaCross-Full. v1/v2: one random item lies on the near bank. v3: that item plus five
    decoys of the same kinds (potion, ring, boots, wand, horn) that do not help.

    No peeking at which item is real: pick up every item on the near bank, then try them one
    at a time until one works. Potion 'q', ring 'P' (+ finger), boots 'W' -> levitate and walk
    over the lava; wand 'z' / horn 'a' (+ 'y' to improvise) -> fire east to freeze the lava.

    Cold rays bounce off walls, so we fire from the westmost square: the ray runs out
    before it can come back to us.
    """

    ITEMS = "!=[/("

    def start(self, env, hint_level=0, cheat=False):
        self.spots: set = set()    # near-bank squares where items were seen
        self.done_spots: set = set()
        self.tried: set = set()    # inventory letters already used
        self.before = {x[0] for x in env.inventory()}
        self.note_items(env)

    def note_items(self, env):
        lava = self.find(env, "}")
        edge = min((c for _, c in lava), default=999)
        for x in self.ITEMS:
            self.spots.update(p for p in self.find(env, x) if p[1] < edge)
        t = self.screen_text(env)
        if "You see here" in t or "There are several objects here" in t or "Things that are here" in t:
            self.spots.add(self.pos(env))

    def passable(self, env, r, c):
        ch = chr(self.chars(env)[r, c])
        lev = int(env.obs["blstats"][nh.NLE_BL_CONDITION]) & nh.BL_MASK_LEV
        return ch in FLOOR or (ch == "}" and bool(lev))

    def plan(self, env):
        text = self.screen_text(env)
        if "Pick up what?" in text:
            return [",", "ENTER"]  # select every item in the pile
        if "Call a" in env._message():
            return "ESC"  # v3: a used-up unknown item asks for a name; skip it
        if "Improvise?" in text:
            return "y"
        if "In what direction?" in text:
            return "l"
        if "ring-finger" in text:
            return "r"
        self.note_items(env)
        here = self.pos(env)
        # 1) A way to '>' exists (levitating, or the lava froze): go.
        stairs = self.find(env, ">")
        if stairs:
            k = self.step_toward(env, stairs)
            if k:
                return k
        # 2) Collect every item on the near bank.
        todo = self.spots - self.done_spots
        if todo:
            if here in todo:
                self.done_spots.add(here)
                return ","
            k = self.step_toward(env, sorted(todo))
            if k:
                return k
            self.done_spots |= todo  # unreachable: give up on them
        # 3) Try the next untried item.
        for line in env.inventory():
            letter, desc = line[0], line[4:]
            if letter in self.before or letter in self.tried:
                continue
            if "potion" in desc:
                self.tried.add(letter)
                return ["q", letter]
            if "ring" in desc:
                self.tried.add(letter)
                return ["P", letter]
            if "boots" in desc:
                self.tried.add(letter)
                return ["W", letter]
            if "wand" in desc or "horn" in desc:
                # Fire east from the westmost square of this row.
                west = min((c for r, c in self.find(env, ".") if r == here[0]), default=here[1])
                if here[1] > west:
                    return "h"
                self.tried.add(letter)
                return ["z", letter] if "wand" in desc else ["a", letter]
        return "s"


def lava_oracle(seed):
    from .agents import OracleAgent

    return OracleAgent(seed)


ORACLES = {
    "lava_potion": lava_oracle,
    "lava_ring": lava_oracle,
    "key_door": KeyDoorOracle,
    "corridor_battle": CorridorOracle,
    "river_boulder": NarrowRiverOracle,
    "key_door_hard": KeyDoorOracle,
    "corridor_battle_hard": CorridorOracle,
    "river_boulder_hard": WideRiverOracle,
    "lava_hard": LavaFullOracle,
}


def play(task: str, seed: int, attempt: int = 0, verbose: bool = False, version: int = 1):
    env = TaskEnv(get_task(task, version))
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


def solve(task: str, seed: int, attempts: int = 8, version: int = 1):
    for a in range(attempts):
        ok, keys, _ = play(task, seed, a, version=version)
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
