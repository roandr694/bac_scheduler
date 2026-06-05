"""
Stage 4: local account-based planner app for sculpting BAC trajectories.

Run with:
    python stage4/app.py

Then open http://localhost:5000 in your browser.
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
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
    build_subject,
)
from drinks import DRINK_PRESETS, DrinkType  # noqa: E402
from feasibility import analyze_feasibility, time_to_threshold  # noqa: E402
from optimizer import optimize_schedule  # noqa: E402
from trajectories import target_from_anchors  # noqa: E402
from stage4.store import (  # noqa: E402
    CustomDrink,
    Phase,
    Plan,
    Profile,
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
app.secret_key = os.environ.get("BAC_SCHEDULER_SECRET", "local-dev-secret-change-me")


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
SUGGESTION_TOLERANCE = 0.002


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


def _all_drink_refs(db, user: Optional[User]) -> List[str]:
    return list(_drink_catalog(db, user).keys())


def _clone_anchor(anchor: Dict[str, Any]) -> Dict[str, Any]:
    out = {"t": float(anchor["t"]), "bac": float(anchor["bac"])}
    if "label" in anchor:
        out["label"] = str(anchor["label"])
    if "weight" in anchor:
        out["weight"] = float(anchor["weight"])
    return out


def _sorted_anchors(anchors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted((_clone_anchor(a) for a in anchors), key=lambda a: a["t"])


def _bac_at(anchors: List[Dict[str, Any]], t_query: float) -> float:
    ordered = _sorted_anchors(anchors)
    if not ordered:
        return 0.0
    times = np.array([a["t"] for a in ordered], dtype=float)
    bacs = np.array([a["bac"] for a in ordered], dtype=float)
    return float(np.interp(float(t_query), times, bacs))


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
    profile = UserProfile(**profile_payload)
    return profile_payload, profile


def _validate_constraints(payload: Optional[Dict[str, Any]]) -> Dict[str, float]:
    out = {**DEFAULT_CONSTRAINTS, **(payload or {})}
    out["safety_ceiling"] = float(out["safety_ceiling"])
    out["passive_window_hr"] = float(out["passive_window_hr"])
    out["max_terminal_window_hr"] = float(out["max_terminal_window_hr"])
    if out["safety_ceiling"] <= 0 or out["safety_ceiling"] > 0.30:
        raise ValueError("Safety ceiling must be between 0.01% and 0.30%.")
    if out["passive_window_hr"] < 0.5 or out["passive_window_hr"] > 8:
        raise ValueError("Passive window must be between 0.5 and 8 hours.")
    if out["max_terminal_window_hr"] < out["passive_window_hr"] or out["max_terminal_window_hr"] > 16:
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
    if out["abv"] <= 0 or out["abv"] > 0.95:
        raise ValueError("ABV must be between 0 and 0.95.")
    if out["volume_ml"] <= 0 or out["volume_ml"] > 2000:
        raise ValueError("Volume must be between 1 and 2000 ml.")
    if out["ka_base_hr"] <= 0 or out["ka_base_hr"] > 10:
        raise ValueError("Absorption rate must be between 0 and 10 h^-1.")
    if out["carbonation_factor"] <= 0 or out["carbonation_factor"] > 3:
        raise ValueError("Carbonation factor must be between 0 and 3.")
    if out["natural_sip_min"] <= 0 or out["natural_sip_min"] > 240:
        raise ValueError("Sip time must be between 0 and 240 minutes.")
    return out


def _validate_phase_payloads(
    phases_payload: Optional[List[Dict[str, Any]]],
    drink_catalog: Dict[str, DrinkType],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    raw_phases = phases_payload or DEFAULT_PHASES
    if not isinstance(raw_phases, list) or not raw_phases:
        raise ValueError("At least one phase is required.")

    sanitized: List[Dict[str, Any]] = []
    itinerary: List[Dict[str, Any]] = []

    for idx, raw in enumerate(raw_phases):
        if not isinstance(raw, dict):
            raise ValueError(f"Phase {idx + 1} must be an object.")
        name = str(raw.get("name") or f"Phase {idx + 1}").strip()[:120]
        duration = float(raw.get("duration", 0))
        mode = raw.get("mode", "zero")
        style = raw.get("style") or None
        if duration <= 0 or duration > 12:
            raise ValueError(f"{name}: duration must be between 0 and 12 hours.")
        if mode not in PHASE_MODES:
            raise ValueError(f"{name}: unsupported phase mode {mode!r}.")
        if style is not None and style not in PHASE_STYLES:
            raise ValueError(f"{name}: unsupported drinking style {style!r}.")

        raw_menu = raw.get("menu") or []
        if isinstance(raw_menu, str) or not isinstance(raw_menu, list):
            raise ValueError(f"{name}: drink menu must be a list.")
        menu_refs = list(raw_menu)
        if mode == "zero":
            menu_refs = []
        elif not menu_refs:
            menu_refs = list(drink_catalog.keys())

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
        opt_phase = {
            "name": name,
            "duration": duration,
            "mode": mode,
            "style": style,
            "menu": [drink_catalog[ref] for ref in menu_refs],
        }
        sanitized.append(clean_phase)
        itinerary.append(opt_phase)
    return sanitized, itinerary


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
        if clean["t"] < 0:
            raise ValueError("Anchor times cannot be negative.")
        if clean["bac"] < 0:
            raise ValueError("Anchor BAC cannot be negative.")
        out.append(clean)
    return _dedupe_anchors(out)


def _default_anchors(
    phases: List[Dict[str, Any]],
    passive_window_hr: float,
    peak_bac: float,
    final_bac: float,
) -> List[Dict[str, float]]:
    total_active = sum(p["duration"] for p in phases if p.get("mode", "zero") != "zero")
    if total_active <= 0:
        total_active = 1.0

    def arc(frac: float) -> float:
        frac = min(max(frac, 0.0), 1.0)
        if frac < 0.5:
            return peak_bac * (0.2 + 0.8 * (frac / 0.5))
        return peak_bac * (1.0 - 0.3 * ((frac - 0.5) / 0.5))

    anchors = [{"t": 0.0, "bac": 0.0, "label": "start"}]
    t = 0.0
    active_elapsed = 0.0
    for phase in phases:
        dur = float(phase["duration"])
        mode = phase.get("mode", "zero")
        if t > 0.01:
            anchors.append({
                "t": t,
                "bac": arc(active_elapsed / total_active),
                "label": f"{phase['name']} start",
            })
        if mode != "zero" and dur > 0.75:
            anchors.append({
                "t": t + dur / 2.0,
                "bac": arc((active_elapsed + dur / 2.0) / total_active),
                "label": f"{phase['name']} mid",
            })
        t += dur
        if mode != "zero":
            active_elapsed += dur

    anchors.append({"t": t, "bac": max(final_bac, 0.5 * peak_bac), "label": "night end"})
    anchors.append({"t": t + passive_window_hr, "bac": final_bac, "label": "passive end"})
    return _dedupe_anchors(anchors)


def _regenerate_anchors(profile: UserProfile, phases: List[Dict[str, Any]], constraints: Dict[str, float]) -> List[Dict[str, Any]]:
    subject = build_subject(profile)
    report = analyze_feasibility(
        subject,
        target_bac=0.06,
        itinerary=phases,
        terminal_target=0.05,
        terminal_window_hr=constraints["passive_window_hr"],
        safety_ceiling=constraints["safety_ceiling"],
    )
    peak_bac = min(0.06, max(0.03, report.max_plateau * 0.9))
    return _default_anchors(
        phases,
        constraints["passive_window_hr"],
        peak_bac=peak_bac,
        final_bac=max(0.02, peak_bac * 0.5),
    )


def _suggested_taper_anchors(
    anchors: List[Dict[str, Any]],
    active_end_hr: float,
    effective_t_end_hr: float,
    terminal_target: float,
    safety_ceiling: float,
) -> List[Dict[str, Any]]:
    active_bac = min(_bac_at(anchors, active_end_hr), safety_ceiling * 0.95)
    kept: List[Dict[str, Any]] = []
    active_anchor_added = False
    for anchor in _sorted_anchors(anchors):
        if anchor["t"] < active_end_hr - 1e-6:
            kept.append(anchor)
        elif abs(anchor["t"] - active_end_hr) <= 1e-6:
            anchor["bac"] = active_bac
            anchor.setdefault("label", "night end")
            kept.append(anchor)
            active_anchor_added = True

    if not active_anchor_added:
        kept.append({"t": active_end_hr, "bac": active_bac, "label": "night end"})

    kept.append({"t": effective_t_end_hr, "bac": terminal_target, "label": "suggested taper"})
    return _dedupe_anchors(kept)


def _build_terminal_analysis(
    profile: UserProfile,
    phases: List[Dict[str, Any]],
    constraints: Dict[str, float],
    anchors: List[Dict[str, Any]],
    goal_key: Optional[str],
) -> Dict[str, Any]:
    goal_key = _normalized_goal_key(goal_key)
    goal = TERMINAL_GOALS[goal_key]
    subject = build_subject(profile)

    safety_ceiling = constraints["safety_ceiling"]
    passive_window_hr = constraints["passive_window_hr"]
    max_terminal_window_hr = constraints["max_terminal_window_hr"]
    active_end_hr = _total_duration(phases)
    terminal_target = goal["target"]
    max_drawn_bac = max((float(a["bac"]) for a in anchors), default=0.0)
    active_end_bac = _bac_at(anchors, active_end_hr)
    warnings: List[str] = []
    suggested_anchors = None
    estimated_decay_hr = None

    if terminal_target is None:
        terminal_window_hr = passive_window_hr
        effective_t_end_hr = active_end_hr + terminal_window_hr
        current_bac_at_effective_end = _bac_at(anchors, effective_t_end_hr)
        feasibility = {
            "max_drawn_bac": max_drawn_bac,
            "current_bac_at_active_end": active_end_bac,
            "current_bac_at_effective_end": current_bac_at_effective_end,
            "max_plateau": None,
            "max_peak": None,
            "drinks_budget": None,
        }
        terminal_enforced_if_optimized = False
    else:
        estimated_decay_hr = time_to_threshold(subject, active_end_bac, terminal_target)
        needed_window = estimated_decay_hr + 0.5 if estimated_decay_hr > 0 else passive_window_hr
        terminal_window_hr = max(passive_window_hr, min(max_terminal_window_hr, needed_window))
        effective_t_end_hr = active_end_hr + terminal_window_hr
        current_bac_at_effective_end = _bac_at(anchors, effective_t_end_hr)

        if needed_window > max_terminal_window_hr:
            warnings.append(
                "The selected goal appears to need more post-night time than this view shows, "
                "so the suggested taper uses the maximum planning window."
            )

        if current_bac_at_effective_end > terminal_target + SUGGESTION_TOLERANCE:
            warnings.append(
                "Your curve asks to stay higher than this goal allows by the end of the "
                "shown window. The optimizer can still follow your curve, or you can use "
                "the suggested taper."
            )
            suggested_anchors = _suggested_taper_anchors(
                anchors,
                active_end_hr,
                effective_t_end_hr,
                terminal_target,
                safety_ceiling,
            )

        terminal_enforced_if_optimized = (
            current_bac_at_effective_end <= terminal_target + SUGGESTION_TOLERANCE
        )
        report = analyze_feasibility(
            subject,
            target_bac=min(max_drawn_bac, safety_ceiling),
            itinerary=phases,
            terminal_target=terminal_target,
            terminal_window_hr=terminal_window_hr,
            safety_ceiling=safety_ceiling,
        )
        feasibility = {
            "max_drawn_bac": max_drawn_bac,
            "current_bac_at_active_end": active_end_bac,
            "current_bac_at_effective_end": current_bac_at_effective_end,
            "max_plateau": report.max_plateau,
            "max_peak": report.max_peak,
            "drinks_budget": report.estimated_max_std_drinks,
        }

    return {
        "terminal_goal": goal_key,
        "terminal_goal_label": goal["label"],
        "terminal_goal_description": goal["description"],
        "terminal_goal_analysis_text": goal["analysis_text"],
        "terminal_target": terminal_target,
        "terminal_window_hr": terminal_window_hr,
        "effective_t_end_hr": effective_t_end_hr,
        "active_end_hr": active_end_hr,
        "estimated_decay_hr": estimated_decay_hr,
        "terminal_enforced_if_optimized": terminal_enforced_if_optimized,
        "feasibility": feasibility,
        "warnings": warnings,
        "suggested_anchors": suggested_anchors,
    }


def _planner_context(data: Dict[str, Any], db, user: Optional[User]) -> Dict[str, Any]:
    profile_payload, profile = _validate_profile_payload(data.get("profile") or DEFAULT_PROFILE)
    constraints = _validate_constraints(data.get("constraints"))
    catalog = _drink_catalog(db, user)
    phases_payload = data.get("phases") or data.get("itinerary") or DEFAULT_PHASES
    phases, itinerary = _validate_phase_payloads(phases_payload, catalog)
    anchors = _validate_anchors(data.get("anchors"))
    terminal_goal = _normalized_goal_key(data.get("terminal_goal", DEFAULT_TERMINAL_GOAL))
    return {
        "profile_payload": profile_payload,
        "profile": profile,
        "constraints": constraints,
        "phases": phases,
        "itinerary": itinerary,
        "anchors": anchors,
        "terminal_goal": terminal_goal,
        "catalog": catalog,
    }


def _default_plan_payload(profile: UserProfile, phases: List[Dict[str, Any]], constraints: Dict[str, float]) -> Dict[str, Any]:
    anchors = _regenerate_anchors(profile, phases, constraints)
    return {
        "name": "Default Night",
        "profile": DEFAULT_PROFILE,
        "constraints": constraints,
        "terminal_goal": DEFAULT_TERMINAL_GOAL,
        "anchors": anchors,
        "phases": phases,
    }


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
    phases, _ = _validate_phase_payloads(payload.get("phases") or payload.get("itinerary"), catalog)
    constraints = _validate_constraints(payload.get("constraints"))
    anchors = _validate_anchors(payload.get("anchors"))
    profile_id = payload.get("profile_id") or plan.profile_id
    if profile_id is not None:
        _profile_for_user(db, user, int(profile_id))
        plan.profile_id = int(profile_id)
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
        traceback.print_exc()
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
        phases, _ = _validate_phase_payloads(data.get("phases") or data.get("itinerary"), catalog)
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
        ctx = _planner_context(data, db, user)
        return jsonify(_build_terminal_analysis(
            ctx["profile"],
            ctx["phases"],
            ctx["constraints"],
            ctx["anchors"],
            ctx["terminal_goal"],
        ))
    except ValueError as e:
        return api_error(str(e), 400)
    except Exception as e:
        traceback.print_exc()
        return api_error(str(e), 400)


@app.route("/api/optimize", methods=["POST"])
def api_optimize():
    try:
        db = db_session()
        data = request.get_json(silent=True) or {}
        user = _current_user(db)
        ctx = _planner_context(data, db, user)

        analysis = _build_terminal_analysis(
            ctx["profile"],
            ctx["phases"],
            ctx["constraints"],
            ctx["anchors"],
            ctx["terminal_goal"],
        )

        bac_cap = ctx["constraints"]["safety_ceiling"] * 0.95
        target = target_from_anchors(ctx["anchors"], bac_cap=bac_cap)
        was_clamped = any(a["bac"] > bac_cap for a in ctx["anchors"])

        terminal_enforced = bool(analysis["terminal_enforced_if_optimized"])
        terminal_target_for_optimizer = analysis["terminal_target"] if terminal_enforced else None

        result = optimize_schedule(
            profile=ctx["profile"],
            itinerary=ctx["itinerary"],
            drink_menu=list(ctx["catalog"].values()),
            target=target,
            safety_ceiling=ctx["constraints"]["safety_ceiling"],
            terminal_target=terminal_target_for_optimizer,
            terminal_window_hr=analysis["terminal_window_hr"],
            enforce_terminal=terminal_enforced,
            percentile=90.0,
            n_mc_samples=int(data.get("n_mc_samples", 30)),
            max_iters=int(data.get("max_iters", 40)),
            lambda_drinks=0.1,
            verbose=False,
        )

        d = result["diagnostics"]
        schedule_events = [
            {
                "t_start": ev.t_start,
                "duration_hr": ev.duration_hr,
                "drink_name": ev.drink.name,
                "grams": ev.grams,
                "std_drinks": ev.grams / 14.0,
                "servings": ev.grams / ev.drink.grams_alcohol,
                "description": ev.describe(),
            }
            for ev in result["schedule"].events
        ]

        terminal_goal_met = None
        if analysis["terminal_target"] is not None:
            terminal_goal_met = d["p_final"] <= analysis["terminal_target"] + 1e-6

        t_arr = result["t"]
        stride = max(1, len(t_arr) // 300)
        return jsonify({
            "trajectory": {
                "t": t_arr[::stride].tolist(),
                "bac_p10": result["bac_p10"][::stride].tolist(),
                "bac_p50": result["bac_p50"][::stride].tolist(),
                "bac_p90": result["bac_p90"][::stride].tolist(),
            },
            "target": {"t": target.t.tolist(), "bac": target.bac.tolist()},
            "schedule": schedule_events,
            "diagnostics": {
                "n_drinks": d["n_drinks"],
                "total_std_drinks": d["total_std"],
                "p_peak": d["p_peak"],
                "p_final": d["p_final"],
                "tracking_err": d["tracking_err"],
                "fitness": d["fitness"],
                "terminal_violation": d["terminal_violation"],
                "safety_ok_peak": d["p_peak"] <= ctx["constraints"]["safety_ceiling"] + 1e-6,
                "terminal_goal_met": terminal_goal_met,
                "terminal_target": analysis["terminal_target"],
                "terminal_enforced": terminal_enforced,
                "terminal_goal_label": analysis["terminal_goal_label"],
            },
            "terminal_analysis": analysis,
            "was_clamped": was_clamped,
        })
    except ValueError as e:
        return api_error(str(e), 400)
    except Exception as e:
        traceback.print_exc()
        return api_error(str(e), 400)


if __name__ == "__main__":
    print("BAC Scheduler app")
    print("Open http://localhost:5000 in your browser")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    app.run(host=host, port=port, debug=False)


__all__ = ["app", "reset_db"]
