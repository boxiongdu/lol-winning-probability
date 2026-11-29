import unittest

from src.game.session import advance_to, create_initial_state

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
                    
    def test_advance_to_updates_clock_and_preserves_gold_lead(self):
        state = create_initial_state(
            [1, 2, 3, 4, 5], [6, 7, 8, 9, 10], starting_gold=2500
        )
        state["blue"]["total_gold"] = 3000

        result = advance_to(state, 30, gold_per_second=2)

        self.assertEqual(result["elapsed_seconds"], 30)
        self.assertEqual(result["blue"]["total_gold"], 3060)
        self.assertEqual(result["red"]["total_gold"], 2560)

    def test_advance_to_rejects_same_or_earlier_time(self):
        state = create_initial_state(
            [1, 2, 3, 4, 5], [6, 7, 8, 9, 10], starting_gold=2500
        )
        state = advance_to(state, 30, gold_per_second=2)

        for target_seconds in (30, 29):
            with self.subTest(target_seconds=target_seconds):
                with self.assertRaises(ValueError):
                    advance_to(state, target_seconds, gold_per_second=2)

    def test_advance_to_keeps_original_state_unchanged(self):
        state = create_initial_state(
            [1, 2, 3, 4, 5], [6, 7, 8, 9, 10], starting_gold=2500
        )
        state["objective_availability"]["dragon"] = True

        result = advance_to(state, 30, gold_per_second=2)
        result["objective_availability"]["dragon"] = False
        result["blue_champion_ids"][0] = 99

        self.assertTrue(state["objective_availability"]["dragon"])
        self.assertEqual(state["blue_champion_ids"], [1, 2, 3, 4, 5])
        self.assertEqual(state["elapsed_seconds"], 0)
        self.assertEqual(state["blue"]["total_gold"], 2500)

    def test_initial_state_copies_starting_objectives(self):
        objectives = {"first_dragon": True}
        state = create_initial_state(
            [1, 2, 3, 4, 5],
            [6, 7, 8, 9, 10],
            starting_gold=2500,
            objectives=objectives,
        )

        self.assertTrue(state["objective_availability"]["first_dragon"])

        state["objective_availability"]["first_dragon"] = False

        self.assertTrue(objectives["first_dragon"])
