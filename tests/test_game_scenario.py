import unittest

from src.game.scenario import load_three_event_scenario, next_event


class NextEventTests(unittest.TestCase):
    def test_events_are_selected_in_order(self):
        scenario = load_three_event_scenario()
        expected_ids = ["early_dragon", "mid_tower", "late_baron"]

        for count, expected_id in enumerate(expected_ids):
            with self.subTest(count=count):
                self.assertEqual(next_event(scenario, count)["id"], expected_id)

    def test_invalid_event_counts_are_rejected(self):
        scenario = load_three_event_scenario()

        for count in (-1, 3, True, 1.0):
            with self.subTest(count=count):
                with self.assertRaises(ValueError):
                    next_event(scenario, count)
