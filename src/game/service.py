from src.game.session import create_initial_state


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
):
    """Create the 00:00 state, predict Blue's win chance, and save the start."""
    state = create_initial_state(
        blue_picks,
        red_picks,
        starting_gold=starting_gold,
    )
    opening_prediction = predictor.predict(state)

    store.create_session(
        session_id,
        initial_state=state,
        random_seed=random_seed,
        versions=versions,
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
