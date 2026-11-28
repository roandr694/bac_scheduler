import os
import unittest

import numpy as np

os.environ["BAC_SCHEDULER_DB"] = ":memory:"

from biology import UserProfile, build_subject, point_estimate_params
from drinks import IntakeQueue, DRINK_PRESETS
from dynamics import rk4_step
from feasibility import time_to_threshold
from optimizer import optimize_schedule
from planner import run_planner
from schedule import build_slot_specs, decode_schedule, encode_bounds
from stage4.app import app, reset_db
from trajectories import target_from_anchors


class SharedPlannerTests(unittest.TestCase):
    def setUp(self):
        reset_db()
        self.client = app.test_client()

    def test_browser_and_native_snapshot_match(self):
        self.client.post("/api/auth/register", json={"username": "testuser", "password": "testpass"})
        drink = self.client.post("/api/drinks", json={
            "name": "Sample", "abv": 0.12, "volume_ml": 140, "ka_base_hr": 2.2,
            "carbonation_factor": 1.1, "natural_sip_min": 10,
        }).get_json()["drink"]
        anchors = [{"t": 0, "bac": 0}, {"t": 0.45, "bac": 0.034, "weight": 1.3},
                   {"t": 1.25, "bac": 0.03}]
        plan = run_planner(operation="defaults")
        plan["profile"].update(sex="female", weightKg=65, mealComposition="carbHeavy")
        plan["phases"] = [dict(plan["phases"][0], name="A", duration=0.5, menu=[drink["key"]]),
                          dict(plan["phases"][1], name="B", duration=0.25)]
        plan["customDrinks"] = [{"key": drink["key"], "name": "Sample", "abv": 0.12,
                                 "volumeMl": 140, "kaBaseHr": 2.2, "carbonationFactor": 1.1,
                                 "naturalSipMin": 10, "isBuiltIn": False}]
        plan.update(quality="quick", taperGoal="veryLowLater", anchors=anchors)
        plan["constraints"].update(afterNightPreviewHr=0.5, maxTaperWindowHr=1, bacUpperLimit=0.031)
        expected = run_planner(plan)
        response = self.client.post("/api/optimize", json={
            "profile": {"sex": "female", "weight_kg": 65, "meal_composition": "carb_heavy"},
            "phases": [{"name": "A", "duration": 0.5, "mode": "continuous", "menu": [drink["key"]]},
                       {"name": "B", "duration": 0.25, "mode": "zero"}],
            "quality": "quick", "terminal_goal": "very_low_later", "anchors": anchors,
            "constraints": {"safety_ceiling": 0.031, "passive_window_hr": 0.5, "max_terminal_window_hr": 1},
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        actual = response.get_json()
        self.assertEqual(actual["target"], expected["target"])
        for web, native in [("t", "t"), ("bac_p10", "bacP10"), ("bac_p50", "bacP50"), ("bac_p90", "bacP90")]:
            self.assertEqual(actual["trajectory"][web], expected["trajectory"][native])
        self.assertTrue(actual["schedule"])
        self.assertEqual([(e["t_start"], e["drink_key"], e["grams"], e["duration_hr"]) for e in actual["schedule"]],
                         [(e["tStart"], e["drinkKey"], e["grams"], e["durationHr"]) for e in expected["schedule"]])
        self.assertEqual(actual["diagnostics"]["fitness"], expected["diagnostics"]["fitness"])
        self.assertEqual(max(actual["trajectory"]["bac_p90"]), actual["diagnostics"]["p_peak"])
        self.assertEqual(actual["trajectory"]["bac_p90"][-1], actual["diagnostics"]["p_final"])
        self.assertLessEqual(actual["diagnostics"]["p_peak"], 0.031)
        self.assertEqual(expected["diagnostics"]["taperLabel"], "Advisory")

    def test_save_preserves_plan_profile_without_changing_original(self):
        cfg = self.client.post("/api/auth/register", json={"username": "tester", "password": "testpass"}).get_json()
        original = cfg["profile"]["weight_kg"]
        saved = self.client.post("/api/plans", json={
            "name": "Copy", "profile_id": cfg["active_profile_id"], "profile": {"weight_kg": 90},
            "quality": "high", "phases": cfg["phases"], "anchors": cfg["anchors"],
        })
        self.assertEqual(saved.status_code, 200)
        restored = self.client.get("/api/config").get_json()
        self.assertEqual(restored["profile"]["weight_kg"], 90)
        self.assertEqual(restored["quality"], "high")
        self.client.get(f"/api/plans/{cfg['active_plan_id']}")
        self.assertEqual(self.client.get("/api/config").get_json()["profile"]["weight_kg"], original)

    def test_empty_selections_rejected(self):
        for phases in [[], [{"name": "Empty", "duration": 1, "mode": "continuous", "menu": []}]]:
            response = self.client.post("/api/regenerate", json={"phases": phases})
            self.assertEqual(response.status_code, 400)


class ScientificEngineTests(unittest.TestCase):
    def test_short_pours_conserve_mass_at_arbitrary_offsets(self):
        params = point_estimate_params(build_subject(UserProfile()), 1)
        for start_seconds in (0, 7.5, 25):
            queue = IntakeQueue()
            queue.add_event(start_seconds / 3600, 30 / 3600, 14, 0)
            end = rk4_step(0, np.zeros((1, 3)), 1 / 60, params, queue)
            self.assertAlmostEqual(end[0, 0], 14)

    def test_full_serving_must_fit_phase(self):
        phases = [{"name": "A", "duration": 0.25, "mode": "discrete"},
                  {"name": "B", "duration": 0.5, "mode": "zero"}]
        slots = build_slot_specs(phases, [DRINK_PRESETS["beer"]])
        _, upper, k, width = encode_bounds(slots)
        self.assertEqual(len(decode_schedule(upper, slots, k, width)), 0)
        phases[0]["duration"] = 0.75
        slots = build_slot_specs(phases, [DRINK_PRESETS["beer"]])
        _, upper, k, width = encode_bounds(slots)
        self.assertEqual(decode_schedule(upper, slots, k, width).events[0].t_end, 0.75)

    def test_decay_time_and_final_verification(self):
        profile = UserProfile()
        subject = build_subject(profile)
        actual = time_to_threshold(subject, 0.04, 0.02)
        self.assertAlmostEqual(actual, subject.Vd_L / subject.Vmax_g_per_hr *
                               (0.2 + subject.Km_g_per_L * np.log(2)))
        result = optimize_schedule(profile, [{"name": "A", "duration": 0.5, "mode": "continuous"}],
                                   [DRINK_PRESETS["beer"]],
                                   target_from_anchors([{"t": 0, "bac": 0}, {"t": 1, "bac": 0.025}]),
                                   n_mc_samples=8, max_iters=2, terminal_window_hr=0.5,
                                   terminal_target=None, safety_ceiling=0.031, verbose=False)
        self.assertEqual(result["diagnostics"]["p_peak"], max(result["bac_p90"]))
        self.assertEqual(result["diagnostics"]["p_final"], result["bac_p90"][-1])
        self.assertLessEqual(max(result["bac_p90"]), 0.031)
