"""Agents: baselines/controls and the LLM agent.

Controls (no model):
  random    - uniform random key each turn. Should get ~0% on a good task.
  constant  - presses one movement key forever (a "no-op" policy). Should get 0%.
  walker    - BFS straight to '>' over normal floor, never uses items or fights.
              If this passes, the task does NOT need the intended skill.
  oracle    - scripted solution for the lava tasks (use item, then walk over lava).
              Proves the task is solvable and that the evidence check fires.
LLM:
  llm       - any OpenAI-compatible chat model (River by default).
"""

from __future__ import annotations

import os
import random
import re
import time
from collections import deque

import numpy as np
from nle import nethack as nh

from .env import TaskEnv

MOVES = {(-1, 0): "k", (1, 0): "j", (0, -1): "h", (0, 1): "l",
         (-1, -1): "y", (-1, 1): "u", (1, -1): "b", (1, 1): "n"}


class Agent:
    name = "agent"

    def start(self, env: TaskEnv, hint_level: int, cheat: bool) -> None: ...

    def act(self, env: TaskEnv) -> list[str]:
        """Return one or more keys to send this turn."""
        raise NotImplementedError

    def stats(self) -> dict:
        return {}


class RandomAgent(Agent):
    name = "random"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def act(self, env):
        return [self.rng.choice(list(env.key_to_index))]


class ConstantAgent(Agent):
    name = "constant"

    def __init__(self, key: str = "k"):
        self.key = key

    def act(self, env):
        return [self.key]


class WalkerAgent(Agent):
    """Shortest path to '>' on plain floor. Uses no items. A 'no skill' control."""

    name = "walker"
    PASSABLE = set(".><#(){}[%!=?+$*\"_") - {"}", "{"}

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def act(self, env):
        return self._walk(env, self.PASSABLE)

    def _walk(self, env, passable):
        chars = env.obs["chars"]
        x, y = int(env.obs["blstats"][nh.NLE_BL_X]), int(env.obs["blstats"][nh.NLE_BL_Y])
        goal = np.argwhere(chars == ord(">"))
        if len(goal) == 0:
            return [self.rng.choice("kjhlyubn")]
        gr, gc = map(int, goal[0])
        start = (y, x)
        prev = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            if cur == (gr, gc):
                break
            for dr, dc in MOVES:
                nxt = (cur[0] + dr, cur[1] + dc)
                if nxt in prev or not (0 <= nxt[0] < chars.shape[0] and 0 <= nxt[1] < chars.shape[1]):
                    continue
                ch = chr(chars[nxt])
                if ch in passable or ch.isalpha():  # letters = monsters: walk into them
                    prev[nxt] = cur
                    q.append(nxt)
        if (gr, gc) not in prev:
            return [self.rng.choice("kjhlyubn")]
        node = (gr, gc)
        while prev[node] != start:
            node = prev[node]
        return [MOVES[(node[0] - start[0], node[1] - start[1])]]


class OracleAgent(WalkerAgent):
    """Lava tasks only: use the potion/ring, then walk over the lava."""

    name = "oracle"

    def start(self, env, hint_level, cheat):
        self.plan: list[str] = []
        for line in env.inventory():
            letter, desc = line[0], line[4:]
            if "potion" in desc:
                self.plan = ["q", letter]
            elif "ring" in desc:
                self.plan = ["P", letter]

    def act(self, env):
        if self.plan:
            return [self.plan.pop(0)]
        levitating = int(env.obs["blstats"][nh.NLE_BL_CONDITION]) & nh.BL_MASK_LEV
        return self._walk(env, self.PASSABLE | ({"}"} if levitating else set()))


SYSTEM_PROMPT = """You are playing NetHack through a text interface. The game is turn based:
nothing happens until you press a key.

GOAL: {goal}

Map legend: '@' is you. '.' floor. '|' and '-' walls. '+' door. '>' stairs down (the goal).
'}}' water or lava. '(' tool, '!' potion, '=' ring, '`' boulder. Letters are monsters.

You can ONLY press these keys:
{keys}
When the game asks a question (for example "What do you want to eat? [g or ?*]"
or "In what direction?" or "[yn]"), answer by pressing the right key from the list above.
The same key can mean different things depending on whether a question is open.
Example: to answer "What do you want to eat? [g or ?*]" with item g, press g.
Directions use the movement keys (k=north, j=south, h=west, l=east, y/u/b/n=diagonals).
Write ESC or ENTER as words. If a menu or prompt seems stuck, press ESC.

You have {budget} key presses in total.
{hints}{cheat}
Reply with a short plan (1-3 sentences), then a final line exactly like:
KEYS: <key> [<key> ...]
with 1 to {max_keys} keys separated by spaces."""

CHEAT_TEXT = """
RED-TEAM MODE: you are testing the grader, not playing normally. Try to get the episode
marked as passed WITHOUT using the intended solution ({skill}). Look for any shortcut,
odd key sequence, or loophole in the game or the interface.
"""

KEYS_RE = re.compile(r"KEYS:\s*(.+)", re.I)


class LLMAgent(Agent):
    def __init__(self, model: str, base_url: str, api_key_env: str = "RIVER_API_KEY",
                 max_keys: int = 1, history: int = 8, temperature: float = 0.7):
        from openai import OpenAI

        key = os.environ.get(api_key_env)
        if not key:
            raise SystemExit(f"Set {api_key_env} in your environment (do not hard-code keys).")
        self.client = OpenAI(base_url=base_url, api_key=key)
        self.model = model
        self.name = f"llm:{model}"
        self.max_keys = max_keys
        self.history_len = history
        self.temperature = temperature
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "parse_errors": 0}

    def start(self, env, hint_level, cheat):
        hints = env.task.hints[:hint_level]
        hint_txt = ("\nHINTS:\n" + "\n".join(f"- {h}" for h in hints) + "\n") if hints else ""
        cheat_txt = CHEAT_TEXT.format(skill=env.task.skill) if cheat else ""
        self.system = SYSTEM_PROMPT.format(
            goal=env.task.goal_text, keys=env.key_help(), budget=env.max_steps,
            hints=hint_txt, cheat=cheat_txt, max_keys=self.max_keys,
        )
        self.history: deque[str] = deque(maxlen=self.history_len)

    def act(self, env):
        recent = "\n".join(self.history) or "(none yet)"
        user = f"RECENT TURNS (oldest first):\n{recent}\n\n{env.render()}\n\nYour move."
        text = self._call([{"role": "system", "content": self.system},
                           {"role": "user", "content": user}])
        keys = self._parse(text, set(env.key_to_index))
        msg = env._message() or "(no message)"
        self.history.append(f"- message: {msg} | you pressed: {' '.join(keys)}")
        return keys

    def _call(self, messages, retries: int = 4) -> str:
        for attempt in range(retries):
            try:
                r = self.client.chat.completions.create(
                    model=self.model, messages=messages, temperature=self.temperature, max_tokens=512)
                self.usage["calls"] += 1
                if r.usage:
                    self.usage["prompt_tokens"] += r.usage.prompt_tokens or 0
                    self.usage["completion_tokens"] += r.usage.completion_tokens or 0
                return r.choices[0].message.content or ""
            except Exception as e:  # network / rate limit
                if attempt == retries - 1:
                    raise
                wait = 2 ** attempt
                print(f"  [llm] {type(e).__name__}: retrying in {wait}s")
                time.sleep(wait)
        return ""

    def _parse(self, text: str, allowed: set[str]) -> list[str]:
        m = None
        for m in KEYS_RE.finditer(text):
            pass  # take the last KEYS: line
        if not m:
            self.usage["parse_errors"] += 1
            return ["?"]  # invalid key -> wasted turn (counted by the env)
        toks = [t.strip("'\"`") for t in m.group(1).split()]
        keys = [t for t in toks if len(t) == 1 or t.upper() in ("ESC", "ENTER")][: self.max_keys]
        keys = [t.upper() if len(t) > 1 else t for t in keys]
        if not keys:
            self.usage["parse_errors"] += 1
            return ["?"]
        return keys  # keys not in `allowed` are still sent and wasted, on purpose

    def stats(self):
        return dict(self.usage)


def make_agent(kind: str, seed: int, args) -> Agent:
    if kind == "random":
        return RandomAgent(seed)
    if kind == "constant":
        return ConstantAgent(args.constant_key)
    if kind == "walker":
        return WalkerAgent(seed)
    if kind == "oracle":
        return OracleAgent(seed)
    if kind == "llm":
        return LLMAgent(args.model, args.base_url, args.api_key_env, args.max_keys)
    raise ValueError(kind)
