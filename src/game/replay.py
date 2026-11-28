import random

from src.game.engine import THREE_EVENT_SIMULATOR_VERSION, resolve_event_action
from src.game.scenario import next_event
from src.game.session import advance_to


def replay_game(
    initial_state,
    actions,
    *,
    random_seed,
    scenario,
    predictor,
    pinned_versions,
    loaded_versions,
):
    """Reproduce a finished game without saving any new transitions."""
    if initial_state["elapsed_seconds"] != 0:
        raise ValueError("Replay must start at 00:00")

    if len(actions) != 3:
        raise ValueError("Replay requires exactly three recorded actions")

    if type(random_seed) is not int or not 0 <= random_seed < 2**63:
        raise ValueError("The game seed must be an integer between 0 and 2**63 - 1")

    if pinned_versions["scenario"] != scenario["version"]:
        raise ValueError("Replay requires the scenario version saved with the game")

    model_versions = predictor.versions
    for name in ("dataset", "features", "opening_model", "in_game_model"):
        if pinned_versions[name] != model_versions.get(name):
            raise ValueError(f"Replay requires the saved {name} version")

    if pinned_versions["simulator"] != THREE_EVENT_SIMULATOR_VERSION:
        raise ValueError("Replay requires the saved simulator version")

    if pinned_versions["champion_catalog"] != loaded_versions.get("champion_catalog"):
        raise ValueError("Replay requires the saved champion catalog version")

    state = initial_state
    opening_prediction = predictor.predict(state)
    decisions = []

    for event_index, (event_id, action_id) in enumerate(actions, start=1):
        event = next_event(scenario, event_index - 1)
        if event_id != event["id"]:
            raise ValueError(f"Expected {event['id']}, got {event_id}")

        event_seed = (random_seed + event_index) % (2**63)
        decision = resolve_event_action(
            state,
            event,
            action_id,
            seed=event_seed,
            gold_per_second=scenario["gold_per_second"],
        )

        state = decision["state"]
        decision["prediction"] = predictor.predict(state)
        decisions.append(decision)

    final_prediction = decisions[-1]["prediction"]
    p_blue = final_prediction["p_blue"]
    finish_seed = (random_seed + 4) % (2**63)
    random_draw = random.Random(finish_seed).random()
    winner = "blue" if random_draw < p_blue else "red"

    final_state = advance_to(
        state,
        scenario["end_seconds"],
        gold_per_second=scenario["gold_per_second"],
    )

    return {
        "opening_prediction": opening_prediction,
        "decisions": decisions,
        "state": final_state,
        "prediction": final_prediction,
        "winner": winner,
        "resolution": {
            "random_seed": finish_seed,
            "random_draw": random_draw,
            "terminal_p_blue": p_blue,
        },
    }
