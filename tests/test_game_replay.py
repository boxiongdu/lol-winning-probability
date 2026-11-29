import unittest
from unittest.mock import Mock

from src.game.replay import replay_game
from src.game.scenario import load_three_event_scenario
from src.game.session import create_initial_state
from src.game.engine import THREE_EVENT_SIMULATOR_VERSION
from src.game.service import finish_session, play_event, start_session

class ReplayTests(unittest.TestCase):
    def test_rejects_a_different_scenario_version(self):
        scenario = load_three_event_scenario()
        initial_state = create_initial_state(
            [1, 2, 3, 4, 5],
            [6, 7, 8, 9, 10],
            starting_gold=scenario["starting_gold"],
            objectives=scenario["objectives"],
        )
        actions = [
            ("early_dragon", "contest_dragon"),
            ("mid_tower", "defend_mid"),
            ("late_baron", "start_baron"),
        ]
        predictor = Mock()

        with self.assertRaisesRegex(ValueError, "scenario version"):
            replay_game(
                initial_state,
                actions,
                random_seed=0,
                scenario=scenario,
                predictor=predictor,
                pinned_versions={"scenario": "different-version"},
                loaded_versions={},
            )

        predictor.predict.assert_not_called()

    def test_replay_matches_the_game_played_through_the_service(self):
        scenario = load_three_event_scenario()
        actions = [
            ("early_dragon", "contest_dragon"),
            ("mid_tower", "defend_mid"),
            ("late_baron", "start_baron"),
        ]
        session_id = "00000000-0000-4000-8000-000000000001"
        game_seed = 0

        predictor = Mock()
        predictor.versions = {
            "dataset": "test-dataset",
            "features": "test-features",
            "opening_model": "test-opening",
            "in_game_model": "test-in-game",
        }
        versions = {
            **predictor.versions,
            "scenario": scenario["version"],
            "simulator": THREE_EVENT_SIMULATOR_VERSION,
            "champion_catalog": "test-catalog",
        }

        def predict(state):
            blue_gold = state["blue"]["total_gold"]
            red_gold = state["red"]["total_gold"]
            p_blue = 0.5 + (blue_gold - red_gold) / 10000

            opening = state["elapsed_seconds"] == 0
            model_key = "opening_model" if opening else "in_game_model"
            return {
                "p_blue": max(0.0, min(1.0, p_blue)),
                "stage": "opening" if opening else "in_game",
                "model_version": predictor.versions[model_key],
                "coverage_warnings": [],
            }

        predictor.predict.side_effect = predict

        saved_session = {}
        store = Mock()
        store.load_session.return_value = saved_session

        def create_draft(session_id, *, initial_state, random_seed, versions):
            saved_session.update(
                initial_state=initial_state,
                current_state=initial_state,
                random_seed=random_seed,
                versions=versions,
                revision=0,
                event_count=0,
                phase="draft",
            )

        def save_transition(session_id, transition_id, **transition):
            self.assertEqual(
                transition["expected_revision"], saved_session["revision"]
            )
            kind = transition["kind"]
            saved_session["revision"] += 1
            saved_session["current_state"] = transition["after_state"]
            saved_session["latest_prediction"] = transition["prediction"]
            saved_session["phase"] = (
                "finished" if kind == "finish" else "in_progress"
            )
            if kind == "decision":
                saved_session["event_count"] += 1

            return {
                "after_state": saved_session["current_state"],
                "prediction_after": saved_session["latest_prediction"],
                "sequence": saved_session["revision"],
                "phase_after": saved_session["phase"],
                "event_id": transition.get("event_id"),
                "action_id": transition.get("action_id"),
                "winner": transition.get("winner"),
                "resolution": transition.get("resolution"),
            }

        store.create_session.side_effect = create_draft
        store.append_transition.side_effect = save_transition

        start = start_session(
            [1, 2, 3, 4, 5],
            [6, 7, 8, 9, 10],
            starting_gold=scenario["starting_gold"],
            objectives=scenario["objectives"],
            predictor=predictor,
            store=store,
            session_id=session_id,
            transition_id="00000000-0000-4000-8000-000000000002",
            random_seed=game_seed,
            versions=versions,
        )

        live_decisions = []
        for number, (event_id, action_id) in enumerate(actions, start=3):
            live_decisions.append(
                play_event(
                    session_id,
                    f"00000000-0000-4000-8000-{number:012d}",
                    event_id,
                    action_id,
                    scenario=scenario,
                    predictor=predictor,
                    store=store,
                )
            )

        finish = finish_session(
            session_id,
            "00000000-0000-4000-8000-000000000006",
            scenario=scenario,
            store=store,
        )

        replay = replay_game(
            saved_session["initial_state"],
            actions,
            random_seed=saved_session["random_seed"],
            scenario=scenario,
            predictor=predictor,
            pinned_versions=saved_session["versions"],
            loaded_versions={"champion_catalog": versions["champion_catalog"]},
        )

        self.assertEqual(replay["opening_prediction"], start["prediction"])
        self.assertEqual(len(replay["decisions"]), len(live_decisions))
        for live, repeated in zip(live_decisions, replay["decisions"]):
            with self.subTest(event=live["event_id"]):
                for field in ("state", "prediction", "resolution"):
                    self.assertEqual(repeated[field], live[field])

        self.assertEqual(replay["state"]["elapsed_seconds"], 1920)
        for field in ("state", "prediction", "winner", "resolution"):
            self.assertEqual(replay[field], finish[field])

        self.assertEqual(store.append_transition.call_count, 5)
