from copy import deepcopy

def create_initial_state(blue_picks, red_picks, *, starting_gold, objectives=None):
    """create the 00:00 game state after both teams select champions"""
    for team, picks in (("Blue", blue_picks), ("Red", red_picks)):
        if not isinstance(picks, (list, tuple)) or len(picks) != 5:
            raise ValueError(f"{team} must select five champions")

        if any(type(champion_id) is not int or champion_id <= 0 for champion_id in picks):
            raise ValueError(f"{team} champion IDs must be positive integers")

    if len(set(blue_picks) | set(red_picks)) != 10:
        raise ValueError("Champion picks must be unique across both teams")

    if type(starting_gold) is not int or starting_gold < 0:
        raise ValueError("Starting gold must be a nonnegative integer")

    starting_stats = {
        "total_gold": starting_gold,
        "kills": 0,
        "towers_destroyed": 0,
        "dragons_secured": 0,
        "barons_secured": 0,
    }

    return {
        "elapsed_seconds": 0,
        "blue_champion_ids": list(blue_picks),
        "red_champion_ids": list(red_picks),
        "blue": starting_stats.copy(),
        "red": starting_stats.copy(),
        "objective_availability": dict(objectives) if objectives is not None else {},
    }

def advance_to(state, target_seconds, *, gold_per_second):
    """advance to later whole second and award equal passive gold"""
    current_seconds = state["elapsed_seconds"]

    if type(target_seconds) is not int or target_seconds <= current_seconds:
        raise ValueError("Target time must be a whole second after the current time")

    if type(gold_per_second) is not int or gold_per_second < 0:
        raise ValueError("Gold per second must be a nonnegative integer")

    seconds_passed = target_seconds - current_seconds
    gold_earned = seconds_passed * gold_per_second

    next_state = deepcopy(state)
    next_state["elapsed_seconds"] = target_seconds

    for team in ("blue", "red"):
        next_state[team]["total_gold"] += gold_earned

    return next_state
