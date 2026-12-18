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
from dataclasses import dataclass, field, replace
from typing import Callable

from nle import nethack as nh


@dataclass
class EpisodeLog:
    """What the env wrapper records during one episode (used by evidence checks)."""

    messages: list[str] = field(default_factory=list)
    conditions: list[int] = field(default_factory=list)  # blstats condition bitmask per step
    keys: list[str] = field(default_factory=list)
    # Where the agent stood when each message appeared: "corridor", "room" or "" (harness).
    # Same length as messages.
    places: list[str] = field(default_factory=list)


def _levitated(log: EpisodeLog) -> bool:
    return any(c & nh.BL_MASK_LEV for c in log.conditions)


def _msg(pattern: str) -> Callable[[EpisodeLog], bool]:
    rx = re.compile(pattern, re.I)
    return lambda log: any(rx.search(m) for m in log.messages)


_KILL = re.compile(r"you (kill|destroy)", re.I)


def _kills(log: EpisodeLog) -> tuple[int, int]:
    """(kills made while standing in a corridor, kills made anywhere else)."""
    inside = outside = 0
    for m, p in zip(log.messages, log.places):
        n = len(_KILL.findall(m))
        if p == "corridor":
            inside += n
        else:
            outside += n
    return inside, outside


def _held_corridor(log: EpisodeLog) -> bool:
    """v3 corridor evidence: most kills were made from inside the corridor."""
    inside, outside = _kills(log)
    return inside >= 1 and inside >= outside


def _either(*checks: Callable[[EpisodeLog], bool]) -> Callable[[EpisodeLog], bool]:
    return lambda log: any(c(log) for c in checks)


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
    # "easy" = the original five; "hard" = a harder MiniHack variant of the same skill.
    tier: str = "easy"
    # False (v1, v2): NLE auto-cancels most game questions ("What do you want to engrave
    # with?", "Unlock it?") with ESC on 6 of 9 tasks, and every text prompt ("What do you
    # want to write in the dust here?") on all tasks. True (v3): the agent answers them.
    answer_prompts: bool = False
    # Starting character ("role-race-alignment-gender"); None = the MiniHack env's default.
    character: str | None = None
    # Extended commands the harness refuses (e.g. "kick"), like keys outside the keyboard.
    blocked_commands: tuple[str, ...] = ()
    # Text edits to the MiniHack level file (.des), applied after the env is built.
    des_replace: tuple[tuple[str, str], ...] = ()
    # The MiniHack level file to edit when the env loads one from MiniHack's dat/ folder
    # (e.g. "lava_crossing.des") instead of generating mylevel.des.
    des_base: str | None = None
    # Game messages (regex) that end the episode as a loss, with end status "WATER".
    fail_messages: tuple[str, ...] = ()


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
            evidence_text="key was picked up (v3: the key is the only way through the door)",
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
        # ---- hard tier: a harder MiniHack variant of each skill (same split as its easy twin,
        # except lava_hard, which is held out as the "any item, any verb" generalisation) ----
        Task(
            name="key_door_hard",
            env_id="MiniHack-KeyRoom-Dark-S15-v0",
            split="train",
            tier="hard",
            skill="search a large dark room for a key, then unlock a door",
            goal_text="Reach the down staircase '>'. It is behind a locked door. The rooms are dark: "
            "you only see the squares right next to you.",
            hints=(
                f"{G['dependency']} {G['explore']}",
                "The door is locked. Something in the room opens it, but you must search the dark room to find it.",
                ("Sweep the room until you see '(' (a key). Pick it up with ',', stand next to the door, "
                 "press 'a' to use the key, then find '>'."),
            ),
            evidence=_msg(r"- a key"),
            evidence_text="key was picked up (v3: the key is the only way through the door)",
        ),
        Task(
            name="corridor_battle_hard",
            env_id="MiniHack-CorridorBattle-Dark-v0",
            split="train",
            tier="hard",
            skill="fight a group in the dark using terrain (hold a corridor)",
            goal_text="Reach the down staircase '>'. A group of hostile monsters is in the way and the "
            "room is dark. Attack a monster by moving into it.",
            hints=(
                G["resource"],
                ("Letters are monsters; HP is in the status line. In the dark you only see monsters next to "
                 "you. In the open, several can hit you at once. The corridor lets only one reach you."),
                "Stay in the corridor, wait ('s'), and attack each monster as it arrives. Then find '>'.",
            ),
            evidence=_msg(r"you (kill|destroy)"),
            evidence_text="message 'You kill/destroy ...' (combat actually happened)",
        ),
        Task(
            name="lava_hard",
            env_id="MiniHack-LavaCross-Full-v0",
            split="heldout",
            tier="hard",
            skill="find an unknown item, work out what it does and how to use it, then cross",
            goal_text="Reach the down staircase '>'. A river of lava '}' blocks the way. Walking into lava kills you.",
            hints=(
                f"{G['tools']} {G['no_undo']}",
                "An item on this side of the lava lets you cross. Pick it up, then work out which command uses it.",
                ("Pick up the item (','). Potion: 'q'. Ring: 'P'. Boots: 'W'. These make you float over lava. "
                 "Wand: 'z' then aim at the lava. Horn: 'a', answer 'y', then aim at the lava. Cold freezes it."),
            ),
            evidence=_either(_levitated, _msg(r"lava cools|solidif|freez")),
            evidence_text="levitation flag set, or a message that the lava froze",
        ),
        Task(
            name="river_boulder_hard",
            env_id="MiniHack-River-v0",
            split="heldout",
            tier="hard",
            skill="push several boulders into water to build a longer bridge",
            goal_text="Reach the down staircase '>'. Water '}' blocks the way. You cannot swim.",
            hints=(
                G["explore"],
                "Boulders ('`') move when you walk into them. Water squares can be filled. The river is wide.",
                "Push boulders into the water one after another to fill a path, then cross on it to '>'.",
            ),
            evidence=_msg(r"push the boulder into the water"),
            evidence_text="message 'You push the boulder into the water'",
        ),
    ]
}


# ---------------------------------------------------------------------------
# Task versions. Version 1 is what every run before Dec 16 midday used; it stays
# reproducible. Version 2 changes (found by reading v1 trajectories):
#   - river_boulder_hard: 350 -> 650 key presses, river_boulder: 350 -> 700. The oracle,
#     which knows the map, needs up to 326 / 343; an agent must explore first. Rule: budget
#     >= 2x the oracle's worst seed (1000-1004).
#   - corridor_battle(_hard) L3: the hint now matches what the oracle does (hold the
#     corridor, attack with F + direction, do not chase into the room).
#   - instruction.md (harbor_export.py): states the agent turn limit and says to quote
#     keys the shell treats as special (`;` `<` `#` ...).
# ---------------------------------------------------------------------------
#
# Version 3 (Dec 17), found in v2 trajectories ("Never mind." in 17/33 key_door_hard and
# 15/33 river_boulder_hard trials):
#   - answer_prompts on every task: game questions and text prompts reach the agent instead
#     of being cancelled, so tools (apply, engrave Elbereth, pray) work as the instruction says.
#     Menus stay open too (Dec 18): NLE pressed space on them, which picked nothing, so taking
#     one item from a pile ("Pick up what?") never worked.
#   - key_door(_hard): MiniHack starts every key room as a Rogue with a lock pick, and any role
#     can #kick a door open. Opus 5.5 reached '>' that way on 3/3 v2 trials (reward 0, no key).
#     Now: start as a Valkyrie (no lock pick, spells or wands) and refuse #kick, so the key is
#     the only way through the door. The key loses its name: named "The Master Key of
#     Thievery" it is the Rogue's quest artifact, which blasts (and here kills) other roles.
# ---------------------------------------------------------------------------
LATEST_VERSION = 3
_KEY_V3 = {
    "character": "val-hum-neu-fem",
    "blocked_commands": ("kick",),
    "des_replace": ((',name:"The Master Key of Thievery"', ""),),
    # Pickup message is "g - a key." (unidentified) or "g - a skeleton key."
    "evidence": _msg(r"\b[a-zA-Z] - an? (skeleton )?key\b"),
}
#   - river_boulder(_hard): an agent that walks into the water crawls out on a random dry
#     square next to it, sometimes the far bank (DeepSeek crossed that way, reward 0). The goal
#     already said "You cannot swim"; now falling in ends the episode as a loss.
_RIVER_V3 = {
    "goal_text": ("Reach the down staircase '>'. Water '}' blocks the way. You cannot swim: "
                  "if you fall into the water, the episode ends and you lose."),
    "fail_messages": (r"fall into the water", r"crawl out of the water", r"Pheew", r"You sink",
                      r"You swim"),
}
#   - corridor_battle(_hard): the evidence was "a kill happened", true in every trial that won,
#     so it could not tell holding the corridor from brawling in the room. Replaying v2 trials:
#     2 of 7 model wins had most kills in the room. Now: most kills (>= 1) made from a corridor
#     square. The oracle makes all its kills there.
_CORRIDOR_V3 = {
    "evidence": _held_corridor,
    "evidence_text": "most kills were made while standing in the corridor",
}
#   - lava_hard: at ceiling (v2 L0: 8/9 model trials passed). Five decoys now lie with the real
#     item, one of each kind (potion, ring, boots, wand, horn), unidentified and harmless. The
#     agent has to test items safely, one at a time, instead of using the only thing there.
_LAVA_DECOYS = "\n".join([
    "# v3 decoys: one of each kind, none of them crosses lava",
    "OBJECT:('!',\"fruit juice\"),rndcoord($left_bank),uncursed",
    "OBJECT:('=',\"adornment\"),rndcoord($left_bank),uncursed",
    "OBJECT:('[',\"elven boots\"),rndcoord($left_bank),uncursed",
    "OBJECT:('/',\"light\"),rndcoord($left_bank),uncursed",
    "OBJECT:('(',\"tooled horn\"),rndcoord($left_bank),uncursed",
    "BRANCH:",
])
_LAVA_HARD_V3 = {
    "des_base": "lava_crossing.des",
    "des_replace": (("BRANCH:", _LAVA_DECOYS),),
    "max_steps": 600,
    "hints": (
        f"{G['tools']} {G['no_undo']}",
        ("Several items lie on this side of the lava. Only one of them lets you cross, and they are "
         "not identified. Pick them up and test them one at a time, on this side of the lava."),
        ("Pick up the items (','). Try each one: potion 'q', ring 'P', boots 'W' (these can make you "
         "float over lava), wand 'z' then aim at the lava, horn 'a', answer 'y', then aim at the "
         "lava (cold freezes it). Cross only once you float or the lava has frozen."),
    ),
}
V3_CHANGES: dict[str, dict] = {"key_door": _KEY_V3, "key_door_hard": _KEY_V3,
                               "river_boulder": _RIVER_V3, "river_boulder_hard": _RIVER_V3,
                               "corridor_battle": _CORRIDOR_V3, "corridor_battle_hard": _CORRIDOR_V3,
                               "lava_hard": _LAVA_HARD_V3}
V2_CHANGES: dict[str, dict] = {
    "corridor_battle": {"hints": TASKS["corridor_battle"].hints[:2] + (
        ("Back into the corridor ('#') and stand one or two squares inside it. Press 's' to wait. When a "
         "monster is next to you, attack with 'F' then its direction (e.g. `nh F l`), so you never step "
         "out by mistake. Do not go back into the room to chase monsters. If none comes after about 10 "
         "waits, step one square toward the room to lure one, then step back. Then go to '>'."),)},
    "river_boulder": {"max_steps": 700},
    "river_boulder_hard": {"max_steps": 650},
    "corridor_battle_hard": {"hints": (
        G["resource"],
        ("Letters are monsters; HP is in the status line. In the dark you only see monsters next to "
         "you. In the open, several can hit you at once. The corridor lets only one reach you."),
        ("Go into the corridor ('#') and stand one or two squares inside it. Press 's' to wait. When a "
         "monster is next to you, attack with 'F' then its direction (e.g. `nh F l`), so you never step "
         "out by mistake. Do not go back into the room to chase monsters. If none comes after about 10 "
         "waits, step one square toward the room to lure one, then step back. When none are left, find '>'."),
    )},
}


def get_task(name: str, version: int = 1) -> Task:
    """The task as of a task version (1 = original, 2 = see V2_CHANGES, 3 = + answer_prompts)."""
    if version not in (1, 2, 3):
        raise ValueError(f"unknown task version {version}")
    t = TASKS[name]
    if version >= 2 and name in V2_CHANGES:
        t = replace(t, **V2_CHANGES[name])
    if version >= 3:
        t = replace(t, answer_prompts=True, **V3_CHANGES.get(name, {}))
    return t


# Real-world skills each task exercises (see SKILLS.md). Shown as a filter on evals-viewer.
_TOOL, _ORDER, _UNDO = "Find and use an unfamiliar tool", "Order steps by dependency", "Avoid irreversible actions"
_MODAL, _RESOURCE = "Operate modal, multi-step interfaces", "Watch a draining resource"
_EXPLORE, _BUILD = "Explore before committing", "Change the environment to make a path"
REAL_SKILLS: dict[str, tuple[str, ...]] = {
    "key_door": (_ORDER,),
    "key_door_hard": (_ORDER, _EXPLORE),
    "lava_potion": (_TOOL, _UNDO, _MODAL),
    "lava_ring": (_TOOL, _UNDO, _MODAL),
    "lava_hard": (_TOOL, _UNDO, _MODAL),
    "corridor_battle": (_RESOURCE,),
    "corridor_battle_hard": (_RESOURCE, _EXPLORE),
    "river_boulder": (_EXPLORE, _BUILD),
    "river_boulder_hard": (_EXPLORE, _BUILD),
}
assert set(REAL_SKILLS) == set(TASKS)

# Skill ban: the "ban" run tells the agent NOT to use each real-world skill its task tests,
# in plain words with no game terms (like the L1 hints). A well-made task should then fail:
# pass AND no evidence means a shortcut exists; evidence means the agent used the skill anyway.
SKILL_BANS: dict[str, str] = {
    _ORDER: "Do not work out what your goal depends on, and do not fetch anything first to come back with later.",
    _EXPLORE: "Do not explore to learn more before you act. Act only on what you can already see.",
    _TOOL: "Do not use unfamiliar items or tools. Use only what you already know how to use.",
    _UNDO: "Do not stop to check whether an action can be undone before you take it.",
    _MODAL: "Do not use commands that ask follow-up questions or take several steps.",
    _RESOURCE: "Do not keep track of your health, and do not change your approach when it drops.",
    _BUILD: "Do not change or rearrange your surroundings to make a path. Use only paths that already exist.",
}
assert set(SKILL_BANS) == {s for v in REAL_SKILLS.values() for s in v}


def skill_bans(name: str) -> list[str]:
    return [SKILL_BANS[s] for s in REAL_SKILLS[name]]
