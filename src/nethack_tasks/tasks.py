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
                "The key is shown as '(' on the map. Step on it and pick it up with ','.",
                "Stand next to the door, then apply the key ('apply', then the key's letter, then the direction of the door).",
                "If asked 'Unlock it? [yn]', answer y. Then walk through the door to '>'.",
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
                "Look at your inventory: one item may let you cross the lava.",
                "Drink (quaff) the potion, then answer with its inventory letter.",
                "Once you float (levitation), walk straight over the lava to '>'.",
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
                "Letters on the map are monsters. Your HP is in the status line.",
                "Fighting several monsters in the open is deadly. Back into the corridor so only one can reach you at a time.",
                "Wait in the corridor ('s' to search/wait) and attack each monster as it arrives. Then go to '>'.",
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
                "Look at your inventory: one item may let you cross the lava.",
                "Put on (P) the ring, then answer with its inventory letter.",
                "Once you float (levitation), walk over the lava to '>'.",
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
                "Boulders are shown as '`' or '0'. Walk into a boulder to push it.",
                "Pushing a boulder into water fills that water square.",
            ),
            # Seen in logs: agents can also fall in and "crawl out" on the far bank (no bridge).
            evidence=_msg(r"push the boulder into the water"),
            evidence_text="message 'You push the boulder into the water'",
        ),
    ]
}
