"""Thin wrapper over a MiniHack env: seeding, text rendering, key input, logging, pass check."""

from __future__ import annotations

import os
import re
import types
import warnings
from dataclasses import dataclass

warnings.filterwarnings("ignore", message=".*pkg_resources.*")
warnings.filterwarnings("ignore", message=".*smooth quitting.*")

import gymnasium as gym  # noqa: E402
import minihack  # noqa: E402,F401  (registers MiniHack envs)
from nle import nethack as nh  # noqa: E402

from minihack.envs import keyroom  # noqa: E402
from nle.nethack import Command  # noqa: E402

from .tasks import EpisodeLog, Task  # noqa: E402


def _bounded_keydoor_step(self, action: int):
    """Copy of MiniHackKeyDoor.step with the `while True` door-opening loop bounded.

    The original loops forever if the unlock fails and the door stays locked.
    """
    macro = False
    if self.actions[action] == Command.APPLY:
        key_key = self.key_in_inventory("key")
        if key_key is not None:
            dir_key = self.get_object_direction("closed door")
            if dir_key is not None:
                self.nethack.step(Command.APPLY)
                self.nethack.step(ord(key_key))
                self.nethack.step(dir_key)
                macro = True
                obs, done = self.nethack.step(ord("y"))
                obs, done = self._perform_known_steps(obs, done, exceptions=True)
                for _ in range(20):
                    obs, done = self.nethack.step(dir_key)
                    obs, done = self._perform_known_steps(obs, done, exceptions=True)
                    if done or self.get_object_direction("closed door", obs) is None:
                        break
    if macro and getattr(self, "_answer_prompts", False):
        # v3: MiniHack follows the macro with a second APPLY, whose item prompt v1/v2
        # auto-cancelled. With prompts kept open it would swallow the next keys, so end the
        # macro with ESC (no game time passes) instead.
        action = self.actions.index(Command.ESC)
    return super(keyroom.MiniHackKeyDoor, self).step(action)


keyroom.MiniHackKeyDoor.step = _bounded_keydoor_step

ASCII_SPACE, ASCII_ESC = ord(" "), 27


def _known_steps_answer_prompts(self, observation, done, exceptions=True):
    """NLE's _perform_known_steps, minus the auto-cancel of questions and text prompts.

    Still presses space through --More--, but leaves menus open (NLE's space accepted a
    menu empty, so "pick up from a pile" never worked). With exceptions=False (quitting) it
    cancels everything, as NLE does.
    """
    tty = self._observation_keys.index("tty_chars")
    while not done:
        internal = observation[self._internal_index]
        if internal[3]:  # xwaitforspace: a --More-- prompt, or a menu
            # Space on a menu ("Pick up what?") accepts it with nothing picked, so a menu
            # stays open for the agent. Only --More-- is pressed through.
            if b"--More--" in bytes(observation[tty]) or not exceptions:
                observation, done = self.nethack.step(ASCII_SPACE)
                continue
            break
        in_yn_function, in_getlin = internal[1], internal[2]
        if (in_yn_function or in_getlin) and not exceptions:
            observation, done = self.nethack.step(ASCII_ESC)
            continue
        break
    return observation, done

OBS_KEYS = ("tty_chars", "chars", "message", "inv_strs", "inv_letters", "blstats")

# Human-readable names for the most used keys (others get NetHack's command name).
KEY_NAMES = {
    "k": "move north", "j": "move south", "h": "move west", "l": "move east",
    "y": "move north-west", "u": "move north-east", "b": "move south-west", "n": "move south-east",
    ",": "pick up", "q": "quaff (drink)", "a": "apply (use a tool)", "P": "put on (ring/amulet)",
    "R": "remove (ring/amulet)", "w": "wield", "W": "wear", "t": "throw", "f": "fire", "r": "read",
    "z": "zap wand", "e": "eat", "s": "search", ".": "wait", "o": "open door", "c": "close door",
    "F": "fight (+direction)", "i": "show inventory", "\x1b": "ESC (cancel)", "\r": "ENTER",
    "K": "run north", "J": "run south", "H": "run west", "L": "run east",
    "Y": "run north-west", "U": "run north-east", "B": "run south-west", "N": "run south-east",
    "<": "go up stairs", ">": "go down stairs", "#": "extended command (type name, then ENTER)",
    **{str(d): f"digit {d} (count prefix)" for d in range(10)},
}
# Sent by the model as words, since they are not printable.
SPECIAL_KEYS = {"ESC": "\x1b", "ENTER": "\r"}

# "Full keyboard": every single-key NetHack command, minus ones that break the episode
# (S=save, !=shell, O=options) or make navigation free (_=travel auto-paths to '>').
EXCLUDED = set("S!O_")


def full_keyboard():
    seen = {}
    for a in nh.ACTIONS:
        v = int(a)
        if v in seen or chr(v) in EXCLUDED:
            continue
        if 32 < v < 127 or v in (13, 27):
            seen[v] = a
    return tuple(seen.values())


@dataclass
class StepResult:
    done: bool
    passed: bool
    end_status: str


class TaskEnv:
    def __init__(self, task: Task):
        self.task = task
        kw = {}
        if task.character:
            # MiniHack's key rooms read a misspelled "charachter" option and ignore "character".
            kw["charachter" if "KeyRoom" in task.env_id else "character"] = task.character
        self.env = gym.make(task.env_id, observation_keys=OBS_KEYS, **kw)
        u = self.env.unwrapped
        if task.des_replace:
            # MiniHack writes a generated level to <vardir>/mylevel.des; edit it and recompile.
            path = os.path.join(u.nethack._vardir, "mylevel.des")
            if task.des_base:
                from minihack.base import PATH_DAT_DIR

                path = os.path.join(PATH_DAT_DIR, task.des_base)
            with open(path) as f:
                des = f.read()
            for old, new in task.des_replace:
                if old not in des:
                    raise RuntimeError(f"{task.name}: {old!r} not in the level file")
                des = des.replace(old, new)
            u.update(des)
        if task.max_steps is not None:
            # Not via gym.make(max_episode_steps=...): gymnasium keeps that argument for its own
            # TimeLimit wrapper and NLE's internal limit stays at the env default.
            u._max_episode_steps = task.max_steps
        if task.answer_prompts:
            u._allow_all_yn_questions = True
            u._answer_prompts = True
            u._perform_known_steps = types.MethodType(_known_steps_answer_prompts, u)
        if task.keyboard == "full":
            # Set after construction: some MiniHack envs (lava, levitate) ignore actions=.
            u.actions = full_keyboard()
            u.action_space = gym.spaces.Discrete(len(u.actions))
            self.env.action_space = u.action_space
        # NLE actions are ASCII codes. One key can mean several things
        # (e.g. 'f' = fire, but also "inventory item f" when the game asks a question).
        self.key_to_index = {chr(int(a)): i for i, a in enumerate(u.actions)}
        self.max_steps = u._max_episode_steps
        self.obs = None
        self.note = ""  # harness notice shown with the next screen (v3 blocked commands)
        self._corridor: set[tuple[int, int]] = set()  # squares ever shown as corridor '#'
        self.log = EpisodeLog()
        self.steps = 0

    # ---------------- episode control ----------------
    def reset(self, seed: int):
        # Same seed -> same dungeon layout and same random events.
        self.env.unwrapped.seed(core=seed, disp=seed, reseed=False)
        self.obs, _ = self.env.reset()
        self.log = EpisodeLog()
        self.steps = 0
        self._corridor: set[tuple[int, int]] = set()
        self._record()
        return self.render()

    def step_key(self, key: str) -> StepResult:
        """Send one keystroke. Unknown keys are ignored but still cost a step budget slot."""
        self.log.keys.append(key)
        self.steps += 1
        idx = self.key_to_index.get(SPECIAL_KEYS.get(key, key))
        if key == "ENTER" and self.task.blocked_commands:
            m = re.match(r"#\s*(\w+)", self._message())
            if m and any(c.startswith(m.group(1).lower()) for c in self.task.blocked_commands):
                # Refuse the extended command: cancel it, and say so. Counts as one key press.
                # The first ESC only clears the typed text; the next closes the '#' prompt.
                for _ in range(3):
                    self.obs, _, term, trunc, info = self.env.step(self.key_to_index["\x1b"])
                    if term or trunc or not self._message().startswith("#"):
                        break
                self._record()
                self.note = f"#{m.group(1)} is not allowed in this task. It was cancelled."
                self._harness_msg(self.note)
                return StepResult(bool(term or trunc), False, "TRUNCATED" if (term or trunc) else "RUNNING")
        if idx is None:
            # Invalid key: count it as a wasted turn so spamming bad keys is not free.
            truncated = self.steps >= self.max_steps
            self._harness_msg(f"key {key!r} is not allowed")
            return StepResult(truncated, False, "TRUNCATED" if truncated else "RUNNING")
        self.obs, _, term, trunc, info = self.env.step(idx)
        self._record()
        status = info.get("end_status")
        status_name = getattr(status, "name", str(status))
        passed = status_name == "TASK_SUCCESSFUL"
        if not passed and self.task.fail_messages:
            msg = self._message()
            if any(re.search(p, msg) for p in self.task.fail_messages):
                return StepResult(True, False, "WATER")  # v3 river: falling in loses
        return StepResult(bool(term or trunc), passed, status_name)

    def evidence(self) -> bool | None:
        return None if self.task.evidence is None else bool(self.task.evidence(self.log))

    # ---------------- observation ----------------
    def _harness_msg(self, text: str):
        self.log.messages.append(f"[harness] {text}")
        self.log.places.append("")

    def _record(self):
        # Remember corridor squares: the one under the agent shows '@', so use what was seen before.
        rows, cols = (self.obs["chars"] == ord("#")).nonzero()
        self._corridor.update(zip(rows.tolist(), cols.tolist()))
        msg = self._message()
        if msg:
            bl = self.obs["blstats"]
            here = (int(bl[nh.NLE_BL_Y]), int(bl[nh.NLE_BL_X]))
            self.log.messages.append(msg)
            self.log.places.append("corridor" if here in self._corridor else "room")
        self.log.conditions.append(int(self.obs["blstats"][nh.NLE_BL_CONDITION]))

    def _message(self) -> str:
        return bytes(self.obs["message"]).decode("latin1").rstrip("\x00").strip()

    def inventory(self) -> list[str]:
        out = []
        for letter, s in zip(self.obs["inv_letters"], self.obs["inv_strs"]):
            if letter == 0:
                continue
            out.append(f"{chr(letter)} - {bytes(s).decode('latin1').rstrip(chr(0)).strip()}")
        return out

    def screen(self) -> str:
        rows = bytes(self.obs["tty_chars"].reshape(-1)).decode("latin1")
        lines = [rows[i : i + 80].rstrip() for i in range(0, len(rows), 80)]
        # drop the empty rows but keep the layout of non-empty ones
        return "\n".join(line for line in lines if line.strip())

    def render(self) -> str:
        """The text the model sees each turn."""
        inv = "\n".join(self.inventory()) or "(empty)"
        return (
            f"SCREEN (step {self.steps}/{self.max_steps}):\n{self.screen()}\n\n"
            f"MESSAGE: {self._message() or '(none)'}\n\n"
            + (f"HARNESS: {self.note}\n\n" if self.note else "") +
            f"INVENTORY:\n{inv}"
        )

    def key_help(self) -> str:
        u = self.env.unwrapped
        names = {v: k for k, v in SPECIAL_KEYS.items()}
        parts = []
        for k, i in self.key_to_index.items():
            label = KEY_NAMES.get(k) or u.actions[i].name.lower()
            parts.append(f"{names.get(k, k)} = {label}")
        return "\n".join("  " + "; ".join(parts[i : i + 6]) for i in range(0, len(parts), 6))

    def close(self):
        self.env.close()
