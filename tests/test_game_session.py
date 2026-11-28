import unittest

from src.game.session import create_initial_state


class InitialStateTests(unittest.TestCase):
    def test_game_starts_at_zero_with_equal_gold(self):
        state = create_initial_state(
            [5, 3, 1, 2, 4], [6, 7, 8, 9, 10], starting_gold=2500
        )

        self.assertEqual(state["elapsed_seconds"], 0)
        self.assertEqual(state["blue"]["total_gold"], 2500)
        self.assertEqual(state["blue"], state["red"])
        self.assertEqual(state["blue_champion_ids"], [5, 3, 1, 2, 4])
        self.assertEqual(state["red_champion_ids"], [6, 7, 8, 9, 10])

    def test_incomplete_picks_are_rejected(self):
        with self.assertRaises(ValueError):
            create_initial_state(
                [1, 2, 3, 4], [6, 7, 8, 9, 10], starting_gold=2500
            )

    def test_changing_original_picks_does_not_change_game(self):
        blue_picks = [1, 2, 3, 4, 5]
        state = create_initial_state(
            blue_picks, [6, 7, 8, 9, 10], starting_gold=2500
        )

        blue_picks[0] = 99
        self.assertEqual(state["blue_champion_ids"], [1, 2, 3, 4, 5])

        state["blue"]["total_gold"] += 100
        self.assertEqual(state["red"]["total_gold"], 2500)

    def test_duplicate_or_invalid_picks_are_rejected(self):
        invalid_picks = (
            [1, 2, 3, 4, 6],
            [1, 1, 2, 3, 4],
            [0, 2, 3, 4, 5],
            [True, 2, 3, 4, 5],
        )

        for blue_picks in invalid_picks:
            with self.subTest(blue_picks=blue_picks):
                with self.assertRaises(ValueError):
                    create_initial_state(
                        blue_picks, [6, 7, 8, 9, 10], starting_gold=2500
                    )
