import os
import tempfile
import unittest

os.environ["BAC_SCHEDULER_DB"] = os.path.join(tempfile.gettempdir(), "bac_scheduler_tests.sqlite3")

from stage4.app import DEFAULT_CONSTRAINTS, DEFAULT_PROFILE, app, reset_db


def comparable_phases(phases):
    comparable = []
    for phase in phases:
        item = {
            "name": phase["name"],
            "duration": phase["duration"],
            "mode": phase["mode"],
            "menu": phase.get("menu", []),
        }
        if phase.get("style") is not None:
            item["style"] = phase["style"]
        comparable.append(item)
    return comparable


class AppPlannerTests(unittest.TestCase):
    def setUp(self):
        reset_db()
        self.client = app.test_client()

    def register(self, username="tester", password="secret1"):
        response = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": password},
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()

    def test_register_login_logout_and_session_config(self):
        data = self.register()

        self.assertEqual(data["user"]["username"], "tester")
        self.assertEqual(len(data["profiles"]), 1)
        self.assertEqual(len(data["plans"]), 1)

        logout = self.client.post("/api/auth/logout", json={})
        self.assertEqual(logout.status_code, 200)
        logged_out = self.client.get("/api/auth/me").get_json()
        self.assertIsNone(logged_out["user"])

        login = self.client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "secret1"},
        )
        self.assertEqual(login.status_code, 200, login.get_data(as_text=True))
        self.assertEqual(login.get_json()["user"]["username"], "tester")

    def test_profile_validation_and_save(self):
        self.register()
        payload = {
            **DEFAULT_PROFILE,
            "weight_kg": 82.5,
            "age_years": 34,
        }
        response = self.client.post(
            "/api/profiles",
            json={"name": "Weekend profile", "profile": payload},
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        profile = response.get_json()["profile"]
        self.assertEqual(profile["name"], "Weekend profile")
        self.assertEqual(profile["weight_kg"], 82.5)

        invalid = self.client.post(
            "/api/profiles",
            json={"name": "Invalid", "profile": {**payload, "weight_kg": -1}},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_custom_drink_can_be_used_in_phase_menu(self):
        self.register()
        drink_response = self.client.post(
            "/api/drinks",
            json={
                "name": "House wine",
                "abv": 0.13,
                "volume_ml": 150,
                "ka_base_hr": 2.4,
                "carbonation_factor": 1.0,
                "natural_sip_min": 35,
            },
        )
        self.assertEqual(drink_response.status_code, 200, drink_response.get_data(as_text=True))
        ref = drink_response.get_json()["drink"]["key"]

        analyze = self.client.post(
            "/api/analyze",
            json={
                "profile": DEFAULT_PROFILE,
                "phases": [{"name": "Dinner", "duration": 2.0, "mode": "continuous", "menu": [ref]}],
                "constraints": DEFAULT_CONSTRAINTS,
                "terminal_goal": "curve_only",
                "anchors": [{"t": 0, "bac": 0}, {"t": 4, "bac": 0.03}],
            },
        )
        self.assertEqual(analyze.status_code, 200, analyze.get_data(as_text=True))

    def test_plan_save_and_load_preserves_state(self):
        data = self.register()
        profile_id = data["profiles"][0]["id"]
        phases = [
            {"name": "Dinner", "duration": 1.0, "mode": "zero", "menu": []},
            {"name": "Bar", "duration": 2.0, "mode": "discrete", "style": "sprinter", "menu": ["beer", "shot"]},
        ]
        anchors = [{"t": 0, "bac": 0}, {"t": 1.0, "bac": 0.02}, {"t": 5.0, "bac": 0.02}]
        response = self.client.post(
            "/api/plans",
            json={
                "name": "Saved bar night",
                "profile_id": profile_id,
                "phases": phases,
                "constraints": DEFAULT_CONSTRAINTS,
                "terminal_goal": "very_low_later",
                "anchors": anchors,
            },
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        plan = response.get_json()["plan"]
        self.assertEqual(plan["name"], "Saved bar night")
        self.assertEqual(comparable_phases(plan["phases"]), phases)
        self.assertEqual(plan["anchors"], anchors)
        self.assertEqual(plan["terminal_goal"], "very_low_later")

        loaded = self.client.get(f"/api/plans/{plan['id']}")
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(comparable_phases(loaded.get_json()["plan"]["phases"]), phases)

    def test_regenerate_reflects_reordered_phase_durations(self):
        self.register()
        phases = [
            {"name": "Club", "duration": 3.0, "mode": "discrete", "style": "sprinter", "menu": ["shot"]},
            {"name": "Ride", "duration": 0.75, "mode": "zero", "menu": []},
        ]
        response = self.client.post(
            "/api/regenerate",
            json={
                "profile": DEFAULT_PROFILE,
                "phases": phases,
                "constraints": DEFAULT_CONSTRAINTS,
            },
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertAlmostEqual(data["total_duration_hr"], 3.75)
        self.assertAlmostEqual(data["anchors"][-2]["t"], 3.75)

    def test_invalid_planner_payloads_return_readable_errors(self):
        self.register()
        invalid_phase = self.client.post(
            "/api/analyze",
            json={
                "profile": DEFAULT_PROFILE,
                "phases": [{"name": "Bad", "duration": 0, "mode": "continuous", "menu": ["beer"]}],
                "constraints": DEFAULT_CONSTRAINTS,
                "terminal_goal": "curve_only",
                "anchors": [{"t": 0, "bac": 0}],
            },
        )
        self.assertEqual(invalid_phase.status_code, 400)
        self.assertIn("duration", invalid_phase.get_json()["error"])

        invalid_drink = self.client.post(
            "/api/analyze",
            json={
                "profile": DEFAULT_PROFILE,
                "phases": [{"name": "Bad", "duration": 1, "mode": "continuous", "menu": ["missing"]}],
                "constraints": DEFAULT_CONSTRAINTS,
                "terminal_goal": "curve_only",
                "anchors": [{"t": 0, "bac": 0}],
            },
        )
        self.assertEqual(invalid_drink.status_code, 400)
        self.assertIn("unknown drink", invalid_drink.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
