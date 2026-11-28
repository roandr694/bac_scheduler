"""
Stage 4: local account-based planner app for sculpting BAC trajectories.

Run with:
    python stage4/app.py

Then open http://localhost:5000 in your browser.
"""

from __future__ import annotations

import os
import sys
import secrets
import math
from typing import Any, Dict, List, Optional, Tuple

from flask import Flask, jsonify, request, send_from_directory, session
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

# Resolve the package root regardless of how this is launched
THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.dirname(THIS_DIR)
sys.path.insert(0, PKG_DIR)

from biology import (  # noqa: E402
    MEAL_COMPOSITION_RATE_MULT,
    MEAL_SIZE_BUFFER,
    TOLERANCE_VMAX_MULT,
    UserProfile,
)
from drinks import DRINK_PRESETS, DrinkType  # noqa: E402
from planner import run_planner
from stage4.engine import snapshot, analysis_response, optimize_response
from stage4.store import (  # noqa: E402
    CustomDrink,
    Phase,
    Plan,
    Profile,
    PlanInputs,
    SessionLocal,
    User,
    db_session,
    dumps_json,
    init_db,
    loads_json,
    reset_db,
)


app = Flask(
    __name__,
    static_folder=os.path.join(THIS_DIR, "static"),
    static_url_path="",
)
app.secret_key = os.environ.get("BAC_SCHEDULER_SECRET") or secrets.token_hex(32)


# ---------------------------------------------------------------------------
# Defaults and enums
# ---------------------------------------------------------------------------

DEFAULT_PROFILE = {
    "sex": "male",
    "weight_kg": 75.0,
    "height_cm": 178.0,
    "age_years": 30.0,
    "tolerance": "moderate",
    "meal_size": "medium",
    "meal_composition": "balanced",
    "hours_since_meal": 2.0,
}

DEFAULT_PHASES = [
    {
        "name": "Pregame",
        "duration": 1.5,
        "mode": "continuous",
        "style": None,
        "menu": ["beer", "wine", "champagne", "spirit_mixed"],
    },
    {"name": "Uber", "duration": 0.5, "mode": "zero", "style": None, "menu": []},
    {
        "name": "Nightclub",
        "duration": 3.0,
        "mode": "discrete",
        "style": "sprinter",
        "menu": ["beer", "wine", "champagne", "spirit_mixed", "shot"],
    },
]

DEFAULT_CONSTRAINTS = {
    "safety_ceiling": 0.15,
    "passive_window_hr": 2.0,
    "max_terminal_window_hr": 8.0,
}

DEFAULT_TERMINAL_GOAL = "curve_only"
TERMINAL_GOALS: Dict[str, Dict[str, Any]] = {
    "curve_only": {
        "key": "curve_only",
        "label": "Curve Only",
        "target": None,
        "description": "Match the curve I drew. Do not require a specific BAC at the end.",
        "analysis_text": (
            "The optimizer treats your drawn curve as the objective. It still simulates "
            "the post-night window, but there is no extra final-BAC requirement."
        ),
    },
    "lower_after_night": {
        "key": "lower_after_night",
        "label": "Lower After Night",
        "target": 0.05,
        "description": (
            "Plan for BAC to trend lower after the active night, without forcing "
            "a very low final value."
        ),
        "analysis_text": (
            "The planner estimates how long the current curve would need to taper "
            "toward 0.05%. This goal is advisory unless you use the suggested curve."
        ),
    },
    "very_low_later": {
        "key": "very_low_later",
        "label": "Very Low Later",
        "target": 0.02,
        "description": "Plan a longer taper toward a very low BAC after the night.",
        "analysis_text": (
            "The planner estimates how long the current curve would need to taper "
            "toward 0.02%. This goal is advisory unless you use the suggested curve."
        ),
    },
}

PHASE_MODES = ("continuous", "zero", "discrete")
PHASE_STYLES = ("sprinter", "marathoner")


init_db()


@app.teardown_appcontext
def remove_db_session(_exc=None):
    SessionLocal.remove()


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def api_error(message: str, status: int = 400):
    return jsonify({"error": message}), status


def _current_user(db) -> Optional[User]:
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.get(User, int(user_id))


def _require_user(db) -> User:
    user = _current_user(db)
    if user is None:
        raise PermissionError("Please log in to use saved profiles, drinks, and plans.")
    return user


def _set_active_plan(plan: Optional[Plan]) -> None:
    if plan is None:
        session.pop("active_plan_id", None)
    else:
        session["active_plan_id"] = int(plan.id)


def _active_plan_for_user(db, user: Optional[User]) -> Optional[Plan]:
    if user is None:
        session.pop("active_plan_id", None)
        return None

    raw_plan_id = session.get("active_plan_id")
    if raw_plan_id:
        try:
            plan = db.get(Plan, int(raw_plan_id))
        except (TypeError, ValueError):
            plan = None
        if plan is not None and plan.user_id == user.id:
            return plan
        session.pop("active_plan_id", None)

    return user.plans[0] if user.plans else None


def _total_duration(phases: List[Dict[str, Any]]) -> float:
    return float(sum(float(p["duration"]) for p in phases))


def _normalized_goal_key(goal_key: Optional[str]) -> str:
    if goal_key in TERMINAL_GOALS:
        return str(goal_key)
    return DEFAULT_TERMINAL_GOAL


def _terminal_goals_response() -> List[Dict[str, Any]]:
    return [
        {
            "key": goal["key"],
            "label": goal["label"],
            "target": goal["target"],
            "description": goal["description"],
            "analysis_text": goal["analysis_text"],
        }
        for goal in TERMINAL_GOALS.values()
    ]


def _builtin_drink_response() -> List[Dict[str, Any]]:
    return [
        {
            "key": k,
            "name": d.name,
            "abv": d.abv,
            "volume_ml": d.volume_ml,
            "ka_base_hr": d.ka_base_hr,
            "carbonation_factor": d.carbonation_factor,
            "natural_sip_min": d.natural_sip_min,
            "std_drinks": d.standard_drinks,
            "builtin": True,
        }
        for k, d in DRINK_PRESETS.items()
    ]


def _custom_drink_to_type(drink: CustomDrink) -> DrinkType:
    return DrinkType(
        drink.name,
        abv=drink.abv,
        volume_ml=drink.volume_ml,
        ka_base_hr=drink.ka_base_hr,
        carbonation_factor=drink.carbonation_factor,
        natural_sip_min=drink.natural_sip_min,
    )


def _drink_catalog(db, user: Optional[User]) -> Dict[str, DrinkType]:
    catalog = dict(DRINK_PRESETS)
    if user is not None:
        for drink in user.custom_drinks:
            catalog[drink.ref] = _custom_drink_to_type(drink)
    return catalog


def _custom_drinks_response(user: Optional[User]) -> List[Dict[str, Any]]:
    if user is None:
        return []
    return [d.to_dict() for d in user.custom_drinks]


def _clone_anchor(anchor: Dict[str, Any]) -> Dict[str, Any]:
    out = {"t": float(anchor["t"]), "bac": float(anchor["bac"])}
    if "label" in anchor:
        out["label"] = str(anchor["label"])
    if "weight" in anchor:
        out["weight"] = float(anchor["weight"])
    return out


def _sorted_anchors(anchors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted((_clone_anchor(a) for a in anchors), key=lambda a: a["t"])


def _dedupe_anchors(anchors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    seen = set()
    for anchor in _sorted_anchors(anchors):
        key = round(anchor["t"], 3)
        if key in seen:
            deduped[-1] = anchor
            continue
        seen.add(key)
        deduped.append(anchor)
    return deduped


def _validate_profile_payload(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], UserProfile]:
    profile_payload = {**DEFAULT_PROFILE, **(payload or {})}
    for key in ("weight_kg", "height_cm", "age_years", "hours_since_meal"):
        profile_payload[key] = float(profile_payload[key])
    if not (35 <= profile_payload["weight_kg"] <= 220 and 120 <= profile_payload["height_cm"] <= 230
            and 18 <= profile_payload["age_years"] <= 100 and 0 <= profile_payload["hours_since_meal"] <= 12):
        raise ValueError("Check weight (35–220 kg), height (120–230 cm), age (18–100) and hours since meal (0–12).")
    profile = UserProfile(**profile_payload)
    return profile_payload, profile


def _validate_constraints(payload: Optional[Dict[str, Any]]) -> Dict[str, float]:
    out = {**DEFAULT_CONSTRAINTS, **(payload or {})}
    out["safety_ceiling"] = float(out["safety_ceiling"])
    out["passive_window_hr"] = float(out["passive_window_hr"])
    out["max_terminal_window_hr"] = float(out["max_terminal_window_hr"])
    if not 0.01 <= out["safety_ceiling"] <= 0.30:
        raise ValueError("Safety ceiling must be between 0.01% and 0.30%.")
    if not 0.5 <= out["passive_window_hr"] <= 8:
        raise ValueError("Passive window must be between 0.5 and 8 hours.")
    if not out["passive_window_hr"] <= out["max_terminal_window_hr"] <= 16:
        raise ValueError("Maximum terminal window must be at least the passive window and no more than 16 hours.")
    return out


def _validate_custom_drink_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("Drink name is required.")
    out = {
        "name": name[:120],
        "abv": float(payload.get("abv", 0)),
        "volume_ml": float(payload.get("volume_ml", 0)),
        "ka_base_hr": float(payload.get("ka_base_hr", 2.5)),
        "carbonation_factor": float(payload.get("carbonation_factor", 1.0)),
        "natural_sip_min": float(payload.get("natural_sip_min", 30.0)),
    }
    if not 0 < out["abv"] <= 0.95:
        raise ValueError("ABV must be between 0 and 0.95.")
    if not 0 < out["volume_ml"] <= 2000:
        raise ValueError("Volume must be between 1 and 2000 ml.")
    if not 0 < out["ka_base_hr"] <= 10:
        raise ValueError("Absorption rate must be between 0 and 10 h^-1.")
    if not 0 < out["carbonation_factor"] <= 3:
        raise ValueError("Carbonation factor must be between 0 and 3.")
    if not 0 < out["natural_sip_min"] <= 240:
        raise ValueError("Sip time must be between 0 and 240 minutes.")
    return out


def _validate_phase_payloads(
    phases_payload: Optional[List[Dict[str, Any]]],
    drink_catalog: Dict[str, DrinkType],
) -> List[Dict[str, Any]]:
    raw_phases = DEFAULT_PHASES if phases_payload is None else phases_payload
    if not isinstance(raw_phases, list) or not raw_phases:
        raise ValueError("At least one phase is required.")

    sanitized: List[Dict[str, Any]] = []

    for idx, raw in enumerate(raw_phases):
        if not isinstance(raw, dict):
            raise ValueError(f"Phase {idx + 1} must be an object.")
        name = str(raw.get("name") or f"Phase {idx + 1}").strip()[:120]
        duration = float(raw.get("duration", 0))
        mode = raw.get("mode", "zero")
        style = raw.get("style") or None
        if not 0 < duration <= 12:
            raise ValueError(f"{name}: duration must be between 0 and 12 hours.")
        if mode not in PHASE_MODES:
            raise ValueError(f"{name}: unsupported phase mode {mode!r}.")
        if style is not None and style not in PHASE_STYLES:
            raise ValueError(f"{name}: unsupported drinking style {style!r}.")

        raw_menu = raw.get("menu", list(drink_catalog))
        if isinstance(raw_menu, str) or not isinstance(raw_menu, list):
            raise ValueError(f"{name}: drink menu must be a list.")
        menu_refs = list(raw_menu)
        if mode == "zero":
            menu_refs = []

        missing = [ref for ref in menu_refs if ref not in drink_catalog]
        if missing:
            raise ValueError(f"{name}: unknown drink option {missing[0]!r}.")
        if mode != "zero" and not menu_refs:
            raise ValueError(f"{name}: choose at least one drink option.")

        clean_phase = {
            "name": name,
            "duration": duration,
            "mode": mode,
            "style": style,
            "menu": menu_refs,
        }
        sanitized.append(clean_phase)
    return sanitized


def _validate_anchors(payload: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    anchors = payload or []
    if not isinstance(anchors, list) or not anchors:
        raise ValueError("At least one target-curve anchor is required.")
    out = []
    for idx, anchor in enumerate(anchors):
        if not isinstance(anchor, dict):
            raise ValueError(f"Anchor {idx + 1} must be an object.")
        if "t" not in anchor or "bac" not in anchor:
            raise ValueError(f"Anchor {idx + 1} must include t and bac.")
        clean = _clone_anchor(anchor)
        if not all(math.isfinite(clean[k]) and clean[k] >= 0 for k in ("t", "bac", "weight") if k in clean):
            raise ValueError("Anchor values must be finite and nonnegative.")
        out.append(clean)
    return _dedupe_anchors(out)


def _regenerate_anchors(profile, phases, constraints):
    return run_planner(snapshot(profile, phases, constraints), "regenerate")


def _planner_context(data, db, user):
    _, profile = _validate_profile_payload(data.get("profile") or DEFAULT_PROFILE)
    constraints = _validate_constraints(data.get("constraints"))
    phases = _validate_phase_payloads(data.get("phases", data.get("itinerary")), _drink_catalog(db, user))
    anchors = _validate_anchors(data.get("anchors"))
    goal = _normalized_goal_key(data.get("terminal_goal"))
    plan = snapshot(profile, phases, constraints, anchors, goal, _custom_drinks_response(user),
                    data.get("quality", "standard"))
    return plan, TERMINAL_GOALS[goal]


def _serialize_plan_state(
    db,
    user: Optional[User],
    active_plan: Optional[Plan],
) -> Dict[str, Any]:
    profiles = [p.to_dict() for p in user.profiles] if user else []
    plans = [p.to_dict() for p in user.plans] if user else []
    custom_drinks = _custom_drinks_response(user)
    profile_payload = DEFAULT_PROFILE
    phases = DEFAULT_PHASES
    constraints = DEFAULT_CONSTRAINTS
    terminal_goal = DEFAULT_TERMINAL_GOAL
    anchors = _regenerate_anchors(UserProfile(**DEFAULT_PROFILE), DEFAULT_PHASES, DEFAULT_CONSTRAINTS)
    active_plan_id = None
    active_profile_id = None

    if active_plan is not None:
        plan_dict = active_plan.to_dict()
        profile_obj = active_plan.profile or (user.profiles[0] if user and user.profiles else None)
        if profile_obj:
            profile_payload = profile_obj.to_profile_payload()
            active_profile_id = profile_obj.id
        profile_payload = plan_dict["profile"] or profile_payload
        phases = plan_dict["phases"] or DEFAULT_PHASES
        constraints = {**DEFAULT_CONSTRAINTS, **plan_dict["constraints"]}
        terminal_goal = plan_dict["terminal_goal"]
        anchors = plan_dict["anchors"] or _regenerate_anchors(UserProfile(**profile_payload), phases, constraints)
        active_plan_id = active_plan.id
    elif user and user.profiles:
        profile_payload = user.profiles[0].to_profile_payload()
        active_profile_id = user.profiles[0].id

    return {
        "user": user.to_public_dict() if user else None,
        "profiles": profiles,
        "plans": plans,
        "custom_drinks": custom_drinks,
        "quality": plan_dict["quality"] if active_plan else "standard",
        "active_plan_id": active_plan_id,
        "active_profile_id": active_profile_id,
        "profile": profile_payload,
        "phases": phases,
        "itinerary": phases,
        "constraints": constraints,
        "terminal_goal": terminal_goal,
        "anchors": anchors,
        "total_duration_hr": _total_duration(phases),
        "t_end_hr": _total_duration(phases) + constraints["passive_window_hr"],
        "drinks": _builtin_drink_response(),
        "terminal_goals": _terminal_goals_response(),
        "default_terminal_goal": DEFAULT_TERMINAL_GOAL,
        "enums": {
            "sex": ["male", "female"],
            "tolerance": list(TOLERANCE_VMAX_MULT),
            "meal_size": list(MEAL_SIZE_BUFFER),
            "meal_composition": list(MEAL_COMPOSITION_RATE_MULT),
            "phase_modes": list(PHASE_MODES),
            "phase_styles": list(PHASE_STYLES),
        },
        "risk_lines": [
            {"bac": 0.02, "label": "negligible"},
            {"bac": 0.05, "label": "light"},
            {"bac": 0.08, "label": "US driving limit"},
            {"bac": 0.15, "label": "heavy impairment"},
        ],
    }


def _create_default_state_for_user(db, user: User) -> None:
    profile_payload, profile_model = _validate_profile_payload(DEFAULT_PROFILE)
    profile = Profile(user_id=user.id, name="Default Profile", **profile_payload)
    db.add(profile)
    db.flush()

    anchors = _regenerate_anchors(profile_model, DEFAULT_PHASES, DEFAULT_CONSTRAINTS)
    plan = Plan(
        user_id=user.id,
        profile_id=profile.id,
        name="Default Night",
        constraints_json=dumps_json(DEFAULT_CONSTRAINTS),
        terminal_goal=DEFAULT_TERMINAL_GOAL,
        anchors_json=dumps_json(anchors),
    )
    db.add(plan)
    db.flush()
    for idx, phase in enumerate(DEFAULT_PHASES):
        db.add(Phase(
            plan_id=plan.id,
            position=idx,
            name=phase["name"],
            duration=phase["duration"],
            mode=phase["mode"],
            style=phase.get("style"),
            menu_json=dumps_json(phase.get("menu", [])),
        ))


def _profile_for_user(db, user: User, profile_id: int) -> Profile:
    profile = db.get(Profile, profile_id)
    if profile is None or profile.user_id != user.id:
        raise LookupError("Profile not found.")
    return profile


def _plan_for_user(db, user: User, plan_id: int) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None or plan.user_id != user.id:
        raise LookupError("Plan not found.")
    return plan


def _custom_drink_for_user(db, user: User, drink_id: int) -> CustomDrink:
    drink = db.get(CustomDrink, drink_id)
    if drink is None or drink.user_id != user.id:
        raise LookupError("Custom drink not found.")
    return drink


def _write_plan_from_payload(db, user: User, plan: Plan, payload: Dict[str, Any]) -> Plan:
    catalog = _drink_catalog(db, user)
    phases = _validate_phase_payloads(payload.get("phases", payload.get("itinerary")), catalog)
    constraints = _validate_constraints(payload.get("constraints"))
    anchors = _validate_anchors(payload.get("anchors"))
    profile_id = payload.get("profile_id") or plan.profile_id
    if profile_id is not None:
        _profile_for_user(db, user, int(profile_id))
        if plan.profile_id != int(profile_id) and plan.inputs and "profile" not in payload:
            plan.inputs.profile_json = None
        plan.profile_id = int(profile_id)
    inputs = plan.inputs or PlanInputs()
    if "profile" in payload:
        profile_payload, _ = _validate_profile_payload(payload["profile"])
        inputs.profile_json = dumps_json(profile_payload)
    quality = payload.get("quality", inputs.quality or "standard")
    if quality not in {"quick", "standard", "high"}:
        raise ValueError("Choose quick, standard or high quality.")
    inputs.quality = quality
    plan.inputs = inputs
    plan.name = str(payload.get("name") or plan.name or "Saved Plan").strip()[:120]
    if not plan.name:
        raise ValueError("Plan name is required.")
    plan.constraints_json = dumps_json(constraints)
    plan.terminal_goal = _normalized_goal_key(payload.get("terminal_goal", plan.terminal_goal))
    plan.anchors_json = dumps_json(anchors)
    plan.phases.clear()
    db.flush()
    for idx, phase in enumerate(phases):
        plan.phases.append(Phase(
            position=idx,
            name=phase["name"],
            duration=phase["duration"],
            mode=phase["mode"],
            style=phase.get("style"),
            menu_json=dumps_json(phase.get("menu", [])),
        ))
    return plan


# ---------------------------------------------------------------------------
# Static route
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

@app.route("/api/auth/register", methods=["POST"])
def api_register():
    db = db_session()
    try:
        data = request.get_json(silent=True) or {}
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        if len(username) < 3:
            return api_error("Username must be at least 3 characters.")
        if len(password) < 6:
            return api_error("Password must be at least 6 characters.")
        user = User(username=username, password_hash=generate_password_hash(password))
        db.add(user)
        db.flush()
        _create_default_state_for_user(db, user)
        db.commit()
        session["user_id"] = user.id
        active_plan = user.plans[0] if user.plans else None
        _set_active_plan(active_plan)
        return jsonify(_serialize_plan_state(db, user, active_plan))
    except IntegrityError:
        db.rollback()
        return api_error("That username is already taken.")
    except Exception as e:
        db.rollback()
        app.logger.exception("Could not create account")
        return api_error(str(e), 500)


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    db = db_session()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    user = db.query(User).filter(User.username == username).one_or_none()
    if user is None or not check_password_hash(user.password_hash, password):
        return api_error("Invalid username or password.", 401)
    session["user_id"] = user.id
    active_plan = user.plans[0] if user.plans else None
    _set_active_plan(active_plan)
    return jsonify(_serialize_plan_state(db, user, active_plan))


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.pop("user_id", None)
    session.pop("active_plan_id", None)
    return jsonify({"ok": True})


@app.route("/api/auth/me")
def api_me():
    db = db_session()
    user = _current_user(db)
    active_plan = _active_plan_for_user(db, user)
    return jsonify(_serialize_plan_state(db, user, active_plan))


# ---------------------------------------------------------------------------
# Planner config and data routes
# ---------------------------------------------------------------------------

@app.route("/api/config")
def api_config():
    db = db_session()
    user = _current_user(db)
    active_plan = _active_plan_for_user(db, user)
    return jsonify(_serialize_plan_state(db, user, active_plan))


@app.route("/api/profiles", methods=["GET", "POST"])
def api_profiles():
    db = db_session()
    try:
        user = _require_user(db)
        if request.method == "GET":
            return jsonify({"profiles": [p.to_dict() for p in user.profiles]})
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "Profile")).strip()[:120]
        payload, _ = _validate_profile_payload(data.get("profile", data))
        profile = Profile(user_id=user.id, name=name, **payload)
        db.add(profile)
        db.commit()
        return jsonify({"profile": profile.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except IntegrityError:
        db.rollback()
        return api_error("A profile with that name already exists.")
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/profiles/<int:profile_id>", methods=["PUT", "DELETE"])
def api_profile_detail(profile_id: int):
    db = db_session()
    try:
        user = _require_user(db)
        profile = _profile_for_user(db, user, profile_id)
        if request.method == "DELETE":
            db.delete(profile)
            db.commit()
            return jsonify({"ok": True})
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", profile.name)).strip()[:120]
        payload, _ = _validate_profile_payload(data.get("profile", data))
        profile.name = name
        for key, value in payload.items():
            setattr(profile, key, value)
        db.commit()
        return jsonify({"profile": profile.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except LookupError as e:
        return api_error(str(e), 404)
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/drinks", methods=["GET", "POST"])
def api_drinks():
    db = db_session()
    try:
        user = _require_user(db)
        if request.method == "GET":
            return jsonify({"custom_drinks": _custom_drinks_response(user)})
        payload = _validate_custom_drink_payload(request.get_json(silent=True) or {})
        drink = CustomDrink(user_id=user.id, **payload)
        db.add(drink)
        db.commit()
        return jsonify({"drink": drink.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except IntegrityError:
        db.rollback()
        return api_error("A custom drink with that name already exists.")
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/drinks/<int:drink_id>", methods=["PUT", "DELETE"])
def api_drink_detail(drink_id: int):
    db = db_session()
    try:
        user = _require_user(db)
        drink = _custom_drink_for_user(db, user, drink_id)
        if request.method == "DELETE":
            if any(drink.ref in loads_json(phase.menu_json, []) for plan in user.plans for phase in plan.phases):
                return api_error("Remove this drink from saved plans before deleting it.", 409)
            db.delete(drink)
            db.commit()
            return jsonify({"ok": True})
        payload = _validate_custom_drink_payload(request.get_json(silent=True) or {})
        for key, value in payload.items():
            setattr(drink, key, value)
        db.commit()
        return jsonify({"drink": drink.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except LookupError as e:
        return api_error(str(e), 404)
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/plans", methods=["GET", "POST"])
def api_plans():
    db = db_session()
    try:
        user = _require_user(db)
        if request.method == "GET":
            return jsonify({"plans": [p.to_dict() for p in user.plans]})
        data = request.get_json(silent=True) or {}
        plan = Plan(
            user_id=user.id,
            profile_id=data.get("profile_id") or (user.profiles[0].id if user.profiles else None),
            name=str(data.get("name") or "Saved Plan").strip()[:120],
            constraints_json=dumps_json(DEFAULT_CONSTRAINTS),
            terminal_goal=DEFAULT_TERMINAL_GOAL,
            anchors_json=dumps_json(_validate_anchors(data.get("anchors"))),
        )
        db.add(plan)
        db.flush()
        _write_plan_from_payload(db, user, plan, data)
        db.commit()
        _set_active_plan(plan)
        return jsonify({"plan": plan.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except IntegrityError:
        db.rollback()
        return api_error("A plan with that name already exists.")
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/plans/<int:plan_id>", methods=["GET", "PUT", "DELETE"])
def api_plan_detail(plan_id: int):
    db = db_session()
    try:
        user = _require_user(db)
        plan = _plan_for_user(db, user, plan_id)
        if request.method == "GET":
            _set_active_plan(plan)
            return jsonify({"plan": plan.to_dict()})
        if request.method == "DELETE":
            was_active = session.get("active_plan_id") == plan.id
            db.delete(plan)
            db.commit()
            if was_active:
                fallback_plan = (
                    db.query(Plan)
                    .filter(Plan.user_id == user.id)
                    .order_by(Plan.id)
                    .first()
                )
                _set_active_plan(fallback_plan)
            return jsonify({"ok": True})
        _write_plan_from_payload(db, user, plan, request.get_json(silent=True) or {})
        db.commit()
        _set_active_plan(plan)
        return jsonify({"plan": plan.to_dict()})
    except PermissionError as e:
        return api_error(str(e), 401)
    except LookupError as e:
        return api_error(str(e), 404)
    except IntegrityError:
        db.rollback()
        return api_error("A plan with that name already exists.")
    except Exception as e:
        db.rollback()
        return api_error(str(e))


@app.route("/api/regenerate", methods=["POST"])
def api_regenerate():
    db = db_session()
    try:
        data = request.get_json(silent=True) or {}
        user = _current_user(db)
        profile_payload, profile = _validate_profile_payload(data.get("profile", DEFAULT_PROFILE))
        constraints = _validate_constraints(data.get("constraints"))
        catalog = _drink_catalog(db, user)
        phases = _validate_phase_payloads(data.get("phases", data.get("itinerary")), catalog)
        anchors = _regenerate_anchors(profile, phases, constraints)
        return jsonify({
            "profile": profile_payload,
            "phases": phases,
            "itinerary": phases,
            "constraints": constraints,
            "anchors": anchors,
            "total_duration_hr": _total_duration(phases),
            "t_end_hr": _total_duration(phases) + constraints["passive_window_hr"],
        })
    except Exception as e:
        return api_error(str(e))


@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    try:
        db = db_session()
        data = request.get_json(silent=True) or {}
        user = _current_user(db)
        plan, goal = _planner_context(data, db, user)
        return jsonify(analysis_response(run_planner(plan, "analyze"), goal))
    except (TypeError, ValueError) as exc:
        return api_error(str(exc))


@app.route("/api/optimize", methods=["POST"])
def api_optimize():
    db = db_session()
    data = request.get_json(silent=True) or {}
    try:
        if "max_iters" in data or "n_mc_samples" in data:
            raise ValueError("Use quality (quick, standard or high) to set the shared search budget.")
        plan, goal = _planner_context(data, db, _current_user(db))
        return jsonify(optimize_response(plan, goal))
    except (TypeError, ValueError) as exc:
        return api_error(str(exc))


if __name__ == "__main__":
    print("BAC Scheduler app")
    print("Open http://localhost:5000 in your browser")
    app.run(host="127.0.0.1", port=5000, debug=False)


__all__ = ["app", "reset_db"]
