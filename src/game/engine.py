"""Resolve one action in the dragon scenario."""

import json
import random
from copy import deepcopy
from pathlib import Path
from src.features.state import TEAM_FIELDS, features
from src.game.session import advance_to

SCENARIO_PATH = (
    Path(__file__).resolve().parents[2]
    / "configs"
    / "scenarios"
    / "dragon.json"
)
SIMULATOR_VERSION = 1
THREE_EVENT_SIMULATOR_VERSION = "2"

def load_scenario():
    return json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))

def resolve_action(state, action_id, seed):
    """
    Apply one action to a copy of the state and return the result
    """
    features(state)
    scenario = load_scenario()
    if action_id not in scenario["actions"]:
        raise ValueError(f"Unknown action: {action_id}")
    action = scenario["actions"][action_id]
    success_chance = action["success_chance"]
    draw = random.Random(seed).random()
    outcome = "success" if draw < success_chance else "failure"
    changes = action[outcome]
    new_state = deepcopy(state)
    new_state["elapsed_seconds"] += changes["seconds"]
    for team in ("blue", "red"):
        for stat, amount in changes[team].items():
            if stat not in TEAM_FIELDS:
                raise ValueError(f"Unknown team stat: {stat}")
            new_state[team][stat] += amount
    features(new_state)
    return {
        "state": new_state,
        "action_id": action_id,
        "outcome": outcome,
        "success_chance": success_chance,
        "draw": draw,
        "seed": seed,
        "scenario_id": scenario["id"],
        "scenario_version": scenario["version"],
        "simulator_version": SIMULATOR_VERSION,
    }

def select_event_action(state, event, action_id):
    """Find the requested action and calculate when it can start."""
    objective = event["objective"]
    if not state["objective_availability"].get(objective, False):
        raise ValueError(f"Objective is unavailable: {objective}")

    start_seconds = max(state["elapsed_seconds"], event["starts_at_seconds"])
    if start_seconds >= event["ends_at_seconds"]:
        raise ValueError(f"The window for {event['id']} has closed")

    for action in event["actions"]:
        if action["id"] == action_id:
            return action, start_seconds

    raise ValueError(f"Action {action_id!r} is unavailable for {event['id']}")

def resolve_event_action(state, event, action_id, *, seed, gold_per_second):
    """Resolve one eligible action and return the updated game state."""
    action, start_seconds = select_event_action(state, event, action_id)
    if type(seed) is not int or not 0 <= seed <= 2**63 - 1:
        raise ValueError("Seed must be an integer between 0 and 2**63 - 1")
    success_chance = action["success_chance"]
    random_draw = random.Random(seed).random()
    outcome = "success" if random_draw < success_chance else "failure"
    changes = action[outcome]

    finish_seconds = start_seconds + changes["duration_seconds"]
    next_state = advance_to(
        state, finish_seconds, gold_per_second=gold_per_second
    )

    for team in ("blue", "red"):
        for stat, amount in changes[team].items():
            if stat not in TEAM_FIELDS:
                raise ValueError(f"Unknown team stat: {stat}")
            next_state[team][stat] += amount

    for objective in changes["objectives_taken"]:
        if not next_state["objective_availability"].get(objective, False):
            raise ValueError(f"Objective is unavailable: {objective}")
        next_state["objective_availability"][objective] = False

    features(next_state)

    return {
        "state": next_state,
        "event_id": event["id"],
        "action_id": action_id,
        "resolution": {
            "outcome": outcome,
            "success_chance": success_chance,
            "random_seed": seed,
            "random_draw": random_draw,
        },
    }
