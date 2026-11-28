"""Translate the existing browser API to and from the native planner schema."""

from dataclasses import asdict
from uuid import UUID

from planner import run_planner


def camel(key):
    first, *rest = key.split("_")
    return first + "".join(part.capitalize() for part in rest)


def snapshot(profile, phases, constraints, anchors=(), goal="curve_only", custom_drinks=(), quality="standard"):
    if quality not in {"quick", "standard", "high"}:
        raise ValueError("Choose quick, standard or high quality.")
    biology = {camel(k): v for k, v in asdict(profile).items()}
    biology["mealComposition"] = camel(biology["mealComposition"])
    modes = {"continuous": "sipOverPhase", "zero": "noDrinks", "discrete": "individualServings"}
    return {
        "profile": biology,
        "phases": [
            {"id": str(UUID(int=i + 1)), "name": p["name"], "duration": p["duration"],
             "mode": modes[p["mode"]], "menu": p["menu"],
             "style": "fast" if p.get("style") == "sprinter" else "relaxed"}
            for i, p in enumerate(phases)
        ],
        "constraints": {
            "bacUpperLimit": constraints["safety_ceiling"],
            "afterNightPreviewHr": constraints["passive_window_hr"],
            "maxTaperWindowHr": constraints["max_terminal_window_hr"],
        },
        "customDrinks": [
            {**{camel(k): d[k] for k in ("key", "name", "abv", "volume_ml", "ka_base_hr",
                                         "carbonation_factor", "natural_sip_min")}, "isBuiltIn": False}
            for d in custom_drinks
        ],
        "taperGoal": camel(goal), "anchors": anchors, "quality": quality,
    }


def fields(data, names):
    return {key: data.get(camel(key)) for key in names.split()}


def analysis_response(analysis, goal):
    return {
        **fields(analysis, "terminal_target terminal_window_hr effective_t_end_hr active_end_hr "
                 "estimated_decay_hr terminal_enforced_if_optimized warnings suggested_anchors"),
        "terminal_goal": goal["key"], "terminal_goal_label": goal["label"],
        "terminal_goal_description": goal["description"],
        "terminal_goal_analysis_text": goal["analysis_text"],
        "feasibility": fields(analysis["feasibility"], "max_drawn_bac current_bac_at_active_end "
                              "current_bac_at_effective_end max_plateau max_peak drinks_budget"),
    }


def optimize_response(plan, goal):
    result = run_planner(plan)
    diagnostics = fields(result["diagnostics"], "n_drinks total_std_drinks p_peak p_final tracking_err "
                         "fitness terminal_violation terminal_goal_met terminal_target terminal_enforced")
    diagnostics.update(safety_ok_peak=result["diagnostics"]["safetyOkPeak"], terminal_goal_label=goal["label"])
    return {
        "schedule": [fields(event, "t_start duration_hr drink_name drink_key grams std_drinks servings description")
                     for event in result["schedule"]],
        "trajectory": fields(result["trajectory"], "t bac_p10 bac_p50 bac_p90"),
        "target": result["target"], "diagnostics": diagnostics,
        "terminal_analysis": analysis_response(result["terminalAnalysis"], goal),
        "was_clamped": result["wasClamped"],
    }
