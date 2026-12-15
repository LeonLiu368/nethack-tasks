"""Task definitions.

Each task = one MiniHack level + a pass check + a "skill evidence" check.

- pass:      the game says the task was completed (reached the goal stairs alive).
- evidence:  a separate signal that the *intended skill* was used
             (e.g. the agent actually levitated over the lava).
A pass without evidence means the task can be beaten some other way:
that is a task bug, not model skill.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from nle import nethack as nh


@dataclass
class EpisodeLog:
    """What the env wrapper records during one episode (used by evidence checks)."""

    messages: list[str] = field(default_factory=list)
    conditions: list[int] = field(default_factory=list)  # blstats condition bitmask per step
    keys: list[str] = field(default_factory=list)


def _levitated(log: EpisodeLog) -> bool:
    return any(c & nh.BL_MASK_LEV for c in log.conditions)


def _msg(pattern: str) -> Callable[[EpisodeLog], bool]:
    rx = re.compile(pattern, re.I)
    return lambda log: any(rx.search(m) for m in log.messages)


@dataclass(frozen=True)
class Task:
    name: str
    env_id: str
    split: str  # "train" (used for tuning / training) or "heldout" (transfer check)
    skill: str
    goal_text: str
    hints: tuple[str, ...]  # hint level k shows hints[:k]
    evidence: Callable[[EpisodeLog], bool] | None
    evidence_text: str
    max_steps: int | None = None  # None = MiniHack default
    # "full" = ~85 NetHack keys (realistic, keeps random baseline honest);
    # "native" = MiniHack's tiny per-task key set (random gets lucky a lot).
    keyboard: str = "full"


# ---------------------------------------------------------------------------
# Hint ladder. Level k shows hints[:k].
#   L1 = GENERIC skill hint: no game terms. The same text can be given on
#        non-game probe tasks, so "L1 helps in the game AND on probes" is
#        evidence that the real-world skill is the bottleneck.
#   L2 = the skill in game terms: what to look for, not the solution.
#   L3 = the exact procedure: an upper bound. If L3 still fails, the problem
#        is the interface or execution, not reasoning.
# ---------------------------------------------------------------------------
GENERIC_HINTS = {
    "dependency": "If the direct way to your goal fails, work out what is missing, get that first, then come back.",
    "tools": "When you are stuck, check what you already have. An unfamiliar item may be the tool you need.",
    "no_undo": "Some actions cannot be undone and end everything. Never test those; find a safe way first.",
    "resource": "Watch your health every turn. If it falls fast, change your approach before it is too late.",
    "explore": "You cannot see everything yet. Explore first, then plan. If no path exists, look for a way to make one.",
}
G = GENERIC_HINTS


TASKS: dict[str, Task] = {
    t.name: t
    for t in [
        Task(
            name="key_door",
            env_id="MiniHack-KeyRoom-S5-v0",
            split="train",
            skill="navigate a random room, pick up a key, unlock a door",
            goal_text="Reach the down staircase '>'. It is behind a locked door.",
            hints=(
                G["dependency"],
                "The door is locked. Something on the map can open it: '(' is an item you can pick up.",
                "Pick up the key with ',', stand next to the door, press 'a' to use the key, then walk to '>'.",
            ),
            # NOTE: MiniHack auto-plays the unlock (apply -> key -> direction -> y -> open)
            # when you press 'a' next to the door with the key. So the skill tested is
            # "find key, carry it to the door, use it", not the full NetHack key dialog.
            evidence=_msg(r"- a key"),
            evidence_text="key was picked up (door can only open via the key macro)",
        ),
        Task(
            name="lava_potion",
            env_id="MiniHack-LavaCross-Levitate-Potion-Inv-Restricted-v0",
            split="train",
            skill="use an unknown item from inventory to cross an obstacle",
            goal_text="Reach the down staircase '>'. A river of lava '}' blocks the way. Walking into lava kills you.",
            hints=(
                f"{G['tools']} {G['no_undo']}",
                "One item in your inventory lets you cross the lava. Work out which one, and which command uses it.",
                "Drink the potion ('q', then its letter). While you float, walk over the lava to '>'.",
            ),
            evidence=_levitated,
            evidence_text="levitation status flag set at some step",
        ),
        Task(
            name="corridor_battle",
            env_id="MiniHack-CorridorBattle-v0",
            split="train",
            skill="fight a group of monsters using terrain (retreat into a corridor)",
            goal_text="Reach the down staircase '>'. A group of hostile monsters is in the way. "
            "Attack a monster by moving into it.",
            hints=(
                G["resource"],
                "Letters are monsters; HP is in the status line. In the open, several can hit you at once. The corridor lets only one reach you.",
                "Back into the corridor, wait ('s'), and attack each monster as it arrives. Then go to '>'.",
            ),
            evidence=_msg(r"you (kill|destroy)"),
            evidence_text="message 'You kill/destroy ...' (combat actually happened)",
        ),
        # ---- held-out: never used for prompt tuning or training ----
        Task(
            name="lava_ring",  # near transfer: same obstacle, different item + verb
            env_id="MiniHack-LavaCross-Levitate-Ring-Inv-Restricted-v0",
            split="heldout",
            skill="use an unknown item (ring) to cross lava",
            goal_text="Reach the down staircase '>'. A river of lava '}' blocks the way. Walking into lava kills you.",
            hints=(
                f"{G['tools']} {G['no_undo']}",
                "One item in your inventory lets you cross the lava. Work out which one, and which command uses it.",
                "Put on the ring ('P', then its letter). While you float, walk over the lava to '>'.",
            ),
            evidence=_levitated,
            evidence_text="levitation status flag set at some step",
        ),
        Task(
            name="river_boulder",  # far transfer: new mechanic (push boulders into water)
            env_id="MiniHack-River-Narrow-v0",
            split="heldout",
            skill="push boulders into water to build a bridge",
            goal_text="Reach the down staircase '>'. Water '}' blocks the way. You cannot swim.",
            hints=(
                G["explore"],
                "Boulders ('`') move when you walk into them. Water squares can be filled.",
                "Push a boulder into the water to fill a square, then cross on it to '>'.",
            ),
            # Seen in logs: agents can also fall in and "crawl out" on the far bank (no bridge).
            evidence=_msg(r"push the boulder into the water"),
            evidence_text="message 'You push the boulder into the water'",
        ),
    ]
}
