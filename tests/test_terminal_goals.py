import copy
import os
import tempfile
import unittest

os.environ.setdefault("BAC_SCHEDULER_DB", os.path.join(tempfile.gettempdir(), "bac_scheduler_tests.sqlite3"))

from biology import UserProfile, build_subject, initial_food_buffer, point_estimate_params
from drinks import DRINK_PRESETS
from optimizer import compute_fitness
from schedule import DrinkEvent, Schedule
from stage4.app import app
from trajectories import target_from_anchors


DEFAULT_ANCHORS = [
    {"t": 0.0, "bac": 0.00, "label": "start"},
    {"t": 1.5, "bac": 0.08, "label": "pregame end"},
    {"t": 5.0, "bac": 0.08, "label": "night end"},
    {"t": 7.0, "bac": 0.08, "label": "passive end"},
]


class TerminalGoalApiTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def analyze(self, terminal_goal, anchors=None):
        response = self.client.post(
            "/api/analyze",
            json={
                "anchors": anchors or DEFAULT_ANCHORS,
                "terminal_goal": terminal_goal,
            },
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()

    def test_curve_only_has_no_terminal_target_or_suggestion(self):
        data = self.analyze("curve_only")

        self.assertEqual(data["terminal_goal"], "curve_only")
        self.assertIsNone(data["terminal_target"])
        self.assertFalse(data["terminal_enforced_if_optimized"])
        self.assertIsNone(data["suggested_anchors"])
        self.assertAlmostEqual(data["effective_t_end_hr"], 7.0)

    def test_lower_after_night_uses_advisory_005_target(self):
        data = self.analyze("lower_after_night")

        self.assertEqual(data["terminal_target"], 0.05)
        self.assertGreaterEqual(data["terminal_window_hr"], 2.0)
        self.assertGreaterEqual(data["effective_t_end_hr"], 7.0)
        self.assertIsNotNone(data["estimated_decay_hr"])

    def test_very_low_later_uses_advisory_002_target(self):
        data = self.analyze("very_low_later")

        self.assertEqual(data["terminal_target"], 0.02)
        self.assertGreaterEqual(data["terminal_window_hr"], 2.0)
        self.assertGreaterEqual(data["effective_t_end_hr"], 7.0)
        self.assertIsNotNone(data["estimated_decay_hr"])

    def test_analyze_suggests_taper_without_mutating_submitted_anchors(self):
        anchors = copy.deepcopy(DEFAULT_ANCHORS)
        data = self.analyze("very_low_later", anchors=anchors)

        self.assertEqual(anchors, DEFAULT_ANCHORS)
        self.assertIsNotNone(data["suggested_anchors"])
        final_anchor = data["suggested_anchors"][-1]
        self.assertAlmostEqual(final_anchor["t"], data["effective_t_end_hr"])
        self.assertAlmostEqual(final_anchor["bac"], 0.02)


class OptimizerFitnessTests(unittest.TestCase):
    def test_terminal_disabled_removes_terminal_penalty(self):
        profile = UserProfile(meal_size="none")
        subject = build_subject(profile)
        params = point_estimate_params(subject, 1)
        schedule = Schedule([
            DrinkEvent(
                t_start=0.0,
                duration_hr=0.01,
                drink=DRINK_PRESETS["shot"],
                grams=DRINK_PRESETS["shot"].grams_alcohol * 6.0,
            )
        ])
        target = target_from_anchors([
            {"t": 0.0, "bac": 0.0},
            {"t": 1.0, "bac": 0.0},
        ])

        _, disabled = compute_fitness(
            schedule,
            params,
            initial_food_buffer(profile, subject),
            target,
            t_end=1.0,
            safety_ceiling=0.15,
            terminal_target=None,
            percentile=90.0,
            lambda_drinks=0.0,
            lambda_smooth=0.0,
        )
        _, enabled = compute_fitness(
            schedule,
            params,
            initial_food_buffer(profile, subject),
            target,
            t_end=1.0,
            safety_ceiling=0.15,
            terminal_target=0.001,
            percentile=90.0,
            lambda_drinks=0.0,
            lambda_smooth=0.0,
        )

        self.assertEqual(disabled["terminal_violation"], 0.0)
        self.assertGreater(enabled["terminal_violation"], 0.0)

    def test_safety_ceiling_penalty_remains_hard(self):
        profile = UserProfile(meal_size="none")
        subject = build_subject(profile)
        params = point_estimate_params(subject, 1)
        schedule = Schedule([
            DrinkEvent(
                t_start=0.0,
                duration_hr=0.01,
                drink=DRINK_PRESETS["shot"],
                grams=DRINK_PRESETS["shot"].grams_alcohol * 6.0,
            )
        ])
        target = target_from_anchors([
            {"t": 0.0, "bac": 0.0},
            {"t": 1.0, "bac": 0.0},
        ])

        _, diagnostics = compute_fitness(
            schedule,
            params,
            initial_food_buffer(profile, subject),
            target,
            t_end=1.0,
            safety_ceiling=0.001,
            terminal_target=None,
            percentile=90.0,
            lambda_drinks=0.0,
            lambda_smooth=0.0,
        )

        self.assertGreater(diagnostics["peak_violation"], 0.0)


if __name__ == "__main__":
    unittest.main()
