"""Display text for C's scenario IDs. Presentation only: no rules or numbers.

Success chances, durations and effects are read from the scenario JSON at
render time, so changing C's scenario never needs a change here.
"""
from __future__ import annotations

EVENTS = {
    "early_dragon": {
        "title": "First dragon",
        "text": "The first dragon has spawned in the bottom river. Red's jungler was last seen on the top side.",
    },
    "mid_tower": {
        "title": "Mid tower",
        "text": "Red's mid-lane outer tower is low. Red is grouping to rotate toward mid.",
    },
    "late_baron": {
        "title": "Baron Nashor",
        "text": "Baron Nashor is up. Taking it could decide the game; losing the fight could too.",
    },
}

ACTIONS = {
    "contest_dragon": "Contest dragon",
    "give_dragon_and_farm": "Give dragon, farm",
    "push_mid_tower": "Push mid tower",
    "defend_mid": "Defend mid",
    "start_baron": "Start Baron",
    "pressure_side_lanes": "Pressure side lanes",
}

STATS = {
    "total_gold": ("Gold", "gold"),
    "kills": ("Kills", "kill"),
    "towers_destroyed": ("Towers", "tower"),
    "dragons_secured": ("Dragons", "dragon"),
    "barons_secured": ("Barons", "Baron"),
}


def pretty(identifier: str) -> str:
    return identifier.replace("_", " ").capitalize()


def event_title(event_id: str | None) -> str:
    return EVENTS.get(event_id, {}).get("title", pretty(event_id or "event"))


def event_text(event_id: str) -> str:
    return EVENTS.get(event_id, {}).get("text", "")


def action_label(action_id: str | None) -> str:
    return ACTIONS.get(action_id, pretty(action_id or "action"))


def effects_text(change: dict) -> str:
    """'Blue +1 dragon, +500 gold · 30s' from a scenario outcome block."""
    parts = []
    for side in ("blue", "red"):
        bits = []
        for stat, amount in change.get(side, {}).items():
            noun = STATS.get(stat, (stat, stat))[1]
            plural = "" if abs(amount) == 1 or noun == "gold" else "s"
            bits.append(f"{amount:+,} {noun}{plural}")
        if bits:
            parts.append(f"{side.capitalize()} " + ", ".join(bits))
    return ("; ".join(parts) or "no change") + f" · {change['duration_seconds']}s"


def clock(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes:02d}:{secs:02d}"
