from src.game.engine import THREE_EVENT_SIMULATOR_VERSION, resolve_event_action
from src.game.scenario import next_event
from src.game.session import advance_to, create_initial_state

import random


def start_session(
    blue_picks,
    red_picks,
    *,
    starting_gold,
    predictor,
    store,
    session_id,
    transition_id,
    random_seed,
    versions,
    objectives=None,
):
    """Create the starting state, get the opening prediction, and save both."""
    state = create_initial_state(
        blue_picks,
        red_picks,
        starting_gold=starting_gold,
        objectives=objectives,
    )
    opening_prediction = predictor.predict(state)
    session_versions = {
        **versions,
        "simulator": THREE_EVENT_SIMULATOR_VERSION,
    }
    store.create_session(
        session_id,
        initial_state=state,
        random_seed=random_seed,
        versions=session_versions,
    )
    saved_start = store.append_transition(
        session_id,
        transition_id,
        expected_revision=0,
        kind="start",
        after_state=state,
        prediction=opening_prediction,
    )

    return {
        "session_id": session_id,
        "state": saved_start["after_state"],
        "prediction": saved_start["prediction_after"],
        "revision": saved_start["sequence"],
        "phase": saved_start["phase_after"],
    }


def play_event(
    session_id,
    transition_id,
    event_id,
    action_id,
    *,
    scenario,
    predictor,
    store,
):
    """Resolve and save the next event in an active session."""
    session = store.load_session(session_id)
    if scenario["version"] != session["versions"]["scenario"]:
        raise ValueError("Load the scenario version saved with this game")
    if session["phase"] != "in_progress":
        raise ValueError("The game must be in progress to play an event")

    completed_events = session["event_count"]
    event = next_event(scenario, completed_events)
    if event_id != event["id"]:
        raise ValueError(f"The next event is {event['id']}")

    event_index = completed_events + 1
    event_seed = (session["random_seed"] + event_index) % (2**63)

    result = resolve_event_action(
        session["current_state"],
        event,
        action_id,
        seed=event_seed,
        gold_per_second=scenario["gold_per_second"],
    )
    prediction = predictor.predict(result["state"])

    saved_decision = store.append_transition(
        session_id,
        transition_id,
        expected_revision=session["revision"],
        kind="decision",
        event_index=event_index,
        event_id=event_id,
        action_id=action_id,
        after_state=result["state"],
        prediction=prediction,
        resolution=result["resolution"],
    )

    return {
        "session_id": session_id,
        "state": saved_decision["after_state"],
        "prediction": saved_decision["prediction_after"],
        "revision": saved_decision["sequence"],
        "phase": saved_decision["phase_after"],
        "event_id": saved_decision["event_id"],
        "action_id": saved_decision["action_id"],
        "resolution": saved_decision["resolution"],
    }

def finish_session(session_id, transition_id, *, scenario, store):
    """Draw a winner from the last saved prediction and finish the game."""
    session = store.load_session(session_id)
    if scenario["version"] != session["versions"]["scenario"]:
        raise ValueError("Load the scenario version saved with this game")
    if session["phase"] != "in_progress" or session["event_count"] != 3:
        raise ValueError("The game can finish only after all three events")

    prediction = session["latest_prediction"]
    p_blue = prediction["p_blue"]
    finish_seed = (session["random_seed"] + 4) % (2**63)
    random_draw = random.Random(finish_seed).random()
    winner = "blue" if random_draw < p_blue else "red"

    final_state = advance_to(
        session["current_state"],
        scenario["end_seconds"],
        gold_per_second=scenario["gold_per_second"],
    )

    saved_finish = store.append_transition(
        session_id,
        transition_id,
        expected_revision=session["revision"],
        kind="finish",
        after_state=final_state,
        prediction=prediction,
        winner=winner,
        resolution={
            "random_seed": finish_seed,
            "random_draw": random_draw,
            "terminal_p_blue": p_blue,
        },
    )

    return {
        "session_id": session_id,
        "state": saved_finish["after_state"],
        "prediction": saved_finish["prediction_after"],
        "revision": saved_finish["sequence"],
        "phase": saved_finish["phase_after"],
        "winner": saved_finish["winner"],
        "resolution": saved_finish["resolution"],
    }
