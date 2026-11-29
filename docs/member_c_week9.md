# Member C — Week 9 game simulation

## Game rules

Both teams pick five champions. The simulator checks that all ten IDs are distinct positive integers and keeps the picks fixed. The game starts at **00:00** with **2,500 gold per team** and zero kills, towers, dragons, and Barons. Both teams earn **33 gold per second**, including time spent on an action. This preserves any lead from earlier decisions. All progression follows the simulation rules from the first state.

| Event | Action start window | Choices |
| --- | --- | --- |
| Dragon | 05:00 up to 06:00 | Contest dragon or give it up and farm |
| Tower | 14:00 up to 15:00 | Push mid tower or defend mid |
| Baron | 25:00 up to 26:00 | Start Baron or pressure side lanes |

The clock advances to the window opening or starts the action immediately if already inside the window. The closing time is excluded. An action may finish after the window closes, and its duration counts once. Each event requires its listed objective to be available. Captured objectives become unavailable, and each event resolves once even if its objective stays up. The [scenario JSON](../configs/scenarios/three_events.json) defines the success chances, durations, and effects.

Event seeds use `(game_seed + event_number) % 2**63`, with events numbered 1–3. The ending uses offset 4. Blue wins if the ending draw is below Blue’s last saved win probability. The game advances to **32:00** and saves the winner separately from that probability.

## Integration for D

Use A’s `SessionStore` and B’s `ChampionPredictor` with the matching model bundle. The example below takes both as inputs. Pass the champion catalog version used to populate the picks. Retain the session ID and each transition ID so you can recover from a failed request.

```python
from uuid import uuid4

from src.game.replay import replay_game
from src.game.scenario import load_three_event_scenario
from src.game.service import finish_session, play_event, start_session


def play_example(store, predictor, blue_picks, red_picks, catalog_version):
    scenario = load_three_event_scenario()
    session_id = str(uuid4())
    transition_ids = [str(uuid4()) for _ in range(5)]
    versions = {
        **predictor.versions,
        "scenario": scenario["version"],
        "champion_catalog": catalog_version,
    }

    start = start_session(
        blue_picks, red_picks,
        starting_gold=scenario["starting_gold"],
        objectives=scenario["objectives"],
        predictor=predictor,
        store=store,
        session_id=session_id,
        transition_id=transition_ids[0],
        random_seed=0,
        versions=versions,
    )

    # In the app, call play_event once each time the player chooses an action.
    actions = [
        ("early_dragon", "contest_dragon"),
        ("mid_tower", "defend_mid"),
        ("late_baron", "start_baron"),
    ]
    decisions = [
        play_event(
            session_id, transition_id, event_id, action_id,
            scenario=scenario, predictor=predictor, store=store,
        )
        for transition_id, (event_id, action_id) in zip(transition_ids[1:4], actions)
    ]
    finish = finish_session(
        session_id, transition_ids[4], scenario=scenario, store=store,
    )

    saved = store.load_session(session_id)
    recorded_actions = [
        (row["event_id"], row["action_id"])
        for row in store.transitions(session_id)
        if row["kind"] == "decision"
    ]
    replay = replay_game(
        saved["initial_state"],
        recorded_actions,
        random_seed=saved["random_seed"],
        scenario=scenario,
        predictor=predictor,
        pinned_versions=saved["versions"],
        loaded_versions={"champion_catalog": catalog_version},
    )
    return start, decisions, finish, replay
```

Display the returned `state`, `prediction["p_blue"]`, and any `coverage_warnings`. Use `resolution` for the action outcome and `winner` for the final result. The service saves the opening prediction and one prediction after each event. Replay checks the saved versions and reproduces the game without writing transitions. Keep old scenario and model versions available for saved games, and bump the scenario version when changing its rules.

If a save fails before committing, retry with the same IDs and inputs. If the save committed and only the reply was lost, retrying an event or finish can be rejected because the session has moved on. Reload the session and check its transition history for the original transition ID before trying again.

Run the game tests from the repository root:

```bash
python -m unittest discover -s tests -p 'test_game_*.py'
```

The automated lifecycle tests use a fake store. B’s real bundle has been exercised with the simulation. An end-to-end run with A’s PostgreSQL store is pending.
