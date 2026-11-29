import unittest

from src.game.engine import resolve_event_action, select_event_action
from src.game.scenario import load_three_event_scenario, next_event
from src.game.session import create_initial_state


class EventActionTests(unittest.TestCase):
    def setUp(self):
        scenario = load_three_event_scenario()
        self.event = next_event(scenario, 0)
        self.gold_per_second = scenario["gold_per_second"]
        self.state = create_initial_state(
            [1, 2, 3, 4, 5],
            [6, 7, 8, 9, 10],
            starting_gold=scenario["starting_gold"],
            objectives=scenario["objectives"],
        )

    def test_dragon_action_starts_at_five_minutes(self):
        action, start_seconds = select_event_action(
            self.state, self.event, "contest_dragon"
        )

        self.assertEqual(action["id"], "contest_dragon")
        self.assertEqual(start_seconds, 300)

    def test_taken_dragon_blocks_action(self):
        self.state["objective_availability"]["first_dragon"] = False

        with self.assertRaisesRegex(ValueError, "Objective is unavailable"):
            select_event_action(self.state, self.event, "contest_dragon")

    def test_action_cannot_start_when_window_closes(self):
        self.state["elapsed_seconds"] = 360

        with self.assertRaisesRegex(ValueError, "window .* has closed"):
            select_event_action(self.state, self.event, "contest_dragon")

    def test_tower_action_is_rejected_during_dragon_event(self):
        with self.assertRaisesRegex(ValueError, "Action .* is unavailable"):
            select_event_action(self.state, self.event, "push_mid_tower")

    def test_successful_contest_awards_dragon_to_blue(self):
        result = resolve_event_action(
            self.state,
            self.event,
            "contest_dragon",
            seed=1,
            gold_per_second=self.gold_per_second,
        )
        state = result["state"]
        gold_after_wait_and_action = 2500 + 330 * 33

        self.assertEqual(result["resolution"]["outcome"], "success")
        self.assertEqual(state["elapsed_seconds"], 330)
        self.assertEqual(state["blue"]["dragons_secured"], 1)
        self.assertEqual(state["red"]["dragons_secured"], 0)
        self.assertEqual(state["blue"]["total_gold"], gold_after_wait_and_action + 500)
        self.assertEqual(state["red"]["total_gold"], gold_after_wait_and_action)
        self.assertFalse(state["objective_availability"]["first_dragon"])
        self.assertTrue(self.state["objective_availability"]["first_dragon"])
        self.assertEqual(self.state["elapsed_seconds"], 0)

    def test_failed_contest_awards_dragon_to_red(self):
        result = resolve_event_action(
            self.state,
            self.event,
            "contest_dragon",
            seed=2,
            gold_per_second=self.gold_per_second,
        )
        state = result["state"]

        self.assertEqual(result["resolution"]["outcome"], "failure")
        self.assertEqual(state["elapsed_seconds"], 335)
        self.assertEqual(state["blue"]["dragons_secured"], 0)
        self.assertEqual(state["red"]["dragons_secured"], 1)
        self.assertFalse(state["objective_availability"]["first_dragon"])

    def test_same_seed_gives_same_result(self):
        first = resolve_event_action(
            self.state,
            self.event,
            "contest_dragon",
            seed=7,
            gold_per_second=self.gold_per_second,
        )
        second = resolve_event_action(
            self.state,
            self.event,
            "contest_dragon",
            seed=7,
            gold_per_second=self.gold_per_second,
        )

        self.assertEqual(first, second)

    def test_dragon_cannot_be_taken_twice(self):
        result = resolve_event_action(
            self.state,
            self.event,
            "contest_dragon",
            seed=1,
            gold_per_second=self.gold_per_second,
        )

        with self.assertRaisesRegex(ValueError, "Objective is unavailable"):
            resolve_event_action(
                result["state"],
                self.event,
                "contest_dragon",
                seed=1,
                gold_per_second=self.gold_per_second,
            )
