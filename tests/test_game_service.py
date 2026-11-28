import unittest
from unittest.mock import Mock

from src.game.service import start_session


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
            versions=self.versions,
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
