import unittest
from unittest.mock import Mock

from src.game.scenario import load_three_event_scenario
from src.game.service import finish_session, play_event, start_session
from src.game.session import create_initial_state
from copy import deepcopy

class StartSessionTests(unittest.TestCase):
    def setUp(self):
        self.blue_picks = [1, 2, 3, 4, 5]
        self.red_picks = [6, 7, 8, 9, 10]
        self.session_id = "00000000-0000-4000-8000-000000000001"
        self.transition_id = "00000000-0000-4000-8000-000000000002"
        self.versions = {
            "dataset": "test-dataset",
            "opening_model": "test-opening",
            "in_game_model": "test-in-game",
            "features": "test-features",
            "scenario": "test-scenario",
            "simulator": "test-simulator",
            "champion_catalog": "test-catalog",
        }
        self.prediction = {
            "p_blue": 0.52,
            "stage": "opening",
            "model_version": self.versions["opening_model"],
            "coverage_warnings": [],
        }

        self.predictor = Mock()
        self.predictor.predict.return_value = self.prediction
        self.store = Mock()

    def start_game(self):
        return start_session(
            self.blue_picks,
            self.red_picks,
            starting_gold=2500,
            predictor=self.predictor,
            store=self.store,
            session_id=self.session_id,
            transition_id=self.transition_id,
            random_seed=42,
            versions=self.versions,
        )

    def test_returns_the_saved_start(self):
        def save_start(*args, after_state, prediction, **kwargs):
            return {
                "after_state": after_state,
                "prediction_after": prediction,
                "sequence": 1,
                "phase_after": "in_progress",
            }

        self.store.append_transition.side_effect = save_start

        result = self.start_game()

        state = result["state"]
        self.assertEqual(result["session_id"], self.session_id)
        self.assertEqual(state["elapsed_seconds"], 0)
        self.assertEqual(result["prediction"], self.prediction)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["phase"], "in_progress")

        self.predictor.predict.assert_called_once_with(state)
        self.store.create_session.assert_called_once_with(
            self.session_id,
            initial_state=state,
            random_seed=42,
            versions={**self.versions, "simulator": "2"},
        )
        self.store.append_transition.assert_called_once_with(
            self.session_id,
            self.transition_id,
            expected_revision=0,
            kind="start",
            after_state=state,
            prediction=self.prediction,
        )

    def test_invalid_picks_skip_prediction_and_saving(self):
        self.blue_picks = [1, 2, 3, 4]

        with self.assertRaises(ValueError):
            self.start_game()

        self.predictor.predict.assert_not_called()
        self.store.create_session.assert_not_called()
        self.store.append_transition.assert_not_called()

    def test_prediction_failure_skips_saving(self):
        self.predictor.predict.side_effect = RuntimeError("model unavailable")

        with self.assertRaisesRegex(RuntimeError, "model unavailable"):
            self.start_game()

        self.store.create_session.assert_not_called()
        self.store.append_transition.assert_not_called()

    def test_start_save_failure_is_raised(self):
        self.store.append_transition.side_effect = RuntimeError("database down")

        with self.assertRaisesRegex(RuntimeError, "database down"):
            self.start_game()

        self.store.create_session.assert_called_once()
        self.store.append_transition.assert_called_once()


class PlayEventTests(unittest.TestCase):
    def setUp(self):
        self.scenario = load_three_event_scenario()
        self.session_id = "00000000-0000-4000-8000-000000000001"
        self.transition_id = "00000000-0000-4000-8000-000000000003"

        initial_state = create_initial_state(
            [1, 2, 3, 4, 5],
            [6, 7, 8, 9, 10],
            starting_gold=self.scenario["starting_gold"],
            objectives=self.scenario["objectives"],
        )

        self.prediction = {
            "p_blue": 0.57,
            "stage": "in_game",
            "model_version": "test-in-game",
            "coverage_warnings": [],
        }
        self.predictor = Mock()
        self.predictor.predict.return_value = self.prediction

        self.saved_session = {
            "phase": "in_progress",
            "revision": 1,
            "event_count": 0,
            "random_seed": 0,
            "current_state": initial_state,
            "versions": {"scenario": self.scenario["version"]},
        }
        self.store = Mock()
        self.store.load_session.return_value = self.saved_session

    def play(self, event_id="early_dragon", action_id="contest_dragon"):
        return play_event(
            self.session_id,
            self.transition_id,
            event_id,
            action_id,
            scenario=self.scenario,
            predictor=self.predictor,
            store=self.store,
        )

    def test_saves_and_returns_the_dragon_decision(self):
        def save_decision(session_id, transition_id, **decision):
            return {
                "after_state": decision["after_state"],
                "prediction_after": decision["prediction"],
                "sequence": 2,
                "phase_after": "in_progress",
                "event_id": decision["event_id"],
                "action_id": decision["action_id"],
                "resolution": decision["resolution"],
            }

        self.store.append_transition.side_effect = save_decision

        result = self.play()

        state = result["state"]
        self.assertEqual(state["elapsed_seconds"], 330)
        self.assertEqual(state["blue"]["dragons_secured"], 1)
        self.assertEqual(result["prediction"], self.prediction)
        self.assertEqual(result["revision"], 2)
        self.assertEqual(result["resolution"]["outcome"], "success")

        self.store.load_session.assert_called_once_with(self.session_id)
        self.predictor.predict.assert_called_once_with(state)
        self.store.append_transition.assert_called_once_with(
            self.session_id,
            self.transition_id,
            expected_revision=1,
            kind="decision",
            event_index=1,
            event_id="early_dragon",
            action_id="contest_dragon",
            after_state=state,
            prediction=self.prediction,
            resolution=result["resolution"],
        )

    def test_rejects_tower_when_dragon_is_next(self):
        with self.assertRaisesRegex(ValueError, "The next event is early_dragon"):
            self.play("mid_tower", "push_mid_tower")

        self.predictor.predict.assert_not_called()
        self.store.append_transition.assert_not_called()

    def test_rejects_event_when_session_is_a_draft(self):
        self.saved_session["phase"] = "draft"

        with self.assertRaisesRegex(ValueError, "The game must be in progress"):
            self.play()

        self.predictor.predict.assert_not_called()
        self.store.append_transition.assert_not_called()

    def test_prediction_failure_skips_saving(self):
        self.predictor.predict.side_effect = RuntimeError("model unavailable")

        with self.assertRaisesRegex(RuntimeError, "model unavailable"):
            self.play()

        self.store.append_transition.assert_not_called()

    def test_save_failure_preserves_last_saved_session(self):
        before = deepcopy(self.saved_session)
        self.store.append_transition.side_effect = RuntimeError("database down")

        with self.assertRaisesRegex(RuntimeError, "database down"):
            self.play()

        self.store.append_transition.assert_called_once()
        self.assertEqual(self.saved_session, before)

    def test_plays_three_events_and_carries_the_state_forward(self):
        def save_decision(session_id, transition_id, **decision):
            self.assertEqual(
                decision["expected_revision"], self.saved_session["revision"]
            )
            self.assertEqual(
                decision["event_index"], self.saved_session["event_count"] + 1
            )

            self.saved_session["current_state"] = decision["after_state"]
            self.saved_session["revision"] += 1
            self.saved_session["event_count"] += 1

            return {
                "after_state": decision["after_state"],
                "prediction_after": decision["prediction"],
                "sequence": self.saved_session["revision"],
                "phase_after": self.saved_session["phase"],
                "event_id": decision["event_id"],
                "action_id": decision["action_id"],
                "resolution": decision["resolution"],
            }

        self.store.append_transition.side_effect = save_decision

        dragon = self.play("early_dragon", "contest_dragon")

        self.transition_id = "00000000-0000-4000-8000-000000000004"
        tower = self.play("mid_tower", "defend_mid")

        self.transition_id = "00000000-0000-4000-8000-000000000005"
        baron = self.play("late_baron", "start_baron")

        self.assertEqual(dragon["state"]["elapsed_seconds"], 330)
        self.assertEqual(tower["state"]["elapsed_seconds"], 865)
        self.assertEqual(baron["state"]["elapsed_seconds"], 1540)
        self.assertEqual(baron["state"]["blue"]["dragons_secured"], 1)
        self.assertEqual(baron["state"]["blue"]["barons_secured"], 1)
        self.assertEqual(self.saved_session["event_count"], 3)
        self.assertEqual(baron["revision"], 4)

        self.transition_id = "00000000-0000-4000-8000-000000000006"
        with self.assertRaisesRegex(ValueError, "There is no next event"):
            self.play("late_baron", "start_baron")

        self.assertEqual(self.store.append_transition.call_count, 3)
        self.assertEqual(self.predictor.predict.call_count, 3)

    def test_cannot_finish_before_three_events(self):
        with self.assertRaisesRegex(ValueError, "only after all three events"):
            finish_session(
                self.session_id,
                self.transition_id,
                scenario=self.scenario,
                store=self.store,
            )

        self.store.append_transition.assert_not_called()

    def test_finish_records_winner_and_keeps_last_prediction(self):
        self.saved_session["event_count"] = 3
        self.saved_session["revision"] = 4
        self.saved_session["latest_prediction"] = self.prediction
        self.saved_session["current_state"]["elapsed_seconds"] = 1540

        def save_finish(session_id, transition_id, **finish):
            return {
                "after_state": finish["after_state"],
                "prediction_after": finish["prediction"],
                "sequence": 5,
                "phase_after": "finished",
                "winner": finish["winner"],
                "resolution": finish["resolution"],
            }

        self.store.append_transition.side_effect = save_finish

        result = finish_session(
            self.session_id,
            self.transition_id,
            scenario=self.scenario,
            store=self.store,
        )

        resolution = result["resolution"]
        self.assertEqual(result["state"]["elapsed_seconds"], 1920)
        self.assertEqual(result["prediction"], self.prediction)
        self.assertEqual(result["phase"], "finished")
        self.assertEqual(result["revision"], 5)
        self.assertEqual(result["winner"], "blue")
        self.assertEqual(resolution["random_seed"], 4)
        self.assertLess(resolution["random_draw"], 0.57)
        self.assertEqual(resolution["terminal_p_blue"], 0.57)

        self.store.append_transition.assert_called_once_with(
            self.session_id,
            self.transition_id,
            expected_revision=4,
            kind="finish",
            after_state=result["state"],
            prediction=self.prediction,
            winner="blue",
            resolution=resolution,
        )
    def test_rejects_a_different_scenario_version(self):
        self.scenario["version"] = "different-version"

        with self.assertRaisesRegex(ValueError, "scenario version saved"):
            self.play()

        self.predictor.predict.assert_not_called()
        self.store.append_transition.assert_not_called()
