"""
Phase-based controller with Monte Carlo feasibility checks.

The optimization problem at each decision step (every dt_control minutes):

    Find a (drink_type, duration, volume) such that
        P[peak_BAC  over horizon > target_bac]      <= 1 - percentile/100
        P[BAC at terminal_time  > terminal_target]  <= 1 - percentile/100
    and the choice is "most satisfying" given those constraints.

Constraints are evaluated on the ensemble percentile (default 90th).
The horizon extends to the end of the last phase plus terminal_window, so
late-absorbing drinks are always caught before being committed.

Modes:
    "continuous" - sip pace determined by drink.natural_sip_min; solve for pour size
    "discrete"   - one serving per decision; solve for pacing duration
    "zero"       - dry phase (e.g., Uber ride); no decisions, state advances
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from biology import (
    UserProfile, SubjectBiology,
    build_subject, initial_food_buffer,
    sample_subject_params,
    MEAL_SIZE_BUFFER,
)
from drinks import DrinkType, IntakeQueue
from dynamics import (
    expand_state, simulate_summary, simulate_with_history,
)


# ---------------------------------------------------------------------------
# Discrete-mode drink selection
# ---------------------------------------------------------------------------

def _discrete_style_multiplier(style: str) -> float:
    """Fraction of natural sip time the user is willing to take."""
    if style == "sprinter":
        return 0.33          # ~5 min for a beer, ~10 sec for a shot
    if style == "marathoner":
        return 1.0           # natural pace
    raise ValueError(f"unknown discrete style: {style!r}")


def _check_feasibility(
    peaks: np.ndarray,
    finals: np.ndarray,
    target: float,
    terminal_target: float,
    percentile: float,
    safety_margin: float = 0.05,   # internal margin to absorb MC noise
) -> Tuple[bool, float, float]:
    """
    Feasibility test. The internal targets used here are 5% tighter than
    the user-facing targets — this absorbs finite-sample variance in the
    p90 estimate (N=100 MC samples) and small integrator drift.
    """
    p_peak = float(np.percentile(peaks, percentile))
    p_final = float(np.percentile(finals, percentile))
    effective_target = target * (1.0 - safety_margin)
    effective_terminal = terminal_target * (1.0 - safety_margin)
    ok = (p_peak <= effective_target) and (p_final <= effective_terminal)
    return ok, p_peak, p_final


def _evaluate_candidate(
    current_t: float,
    y_ens: np.ndarray,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
    drink: DrinkType,
    duration_hr: float,
    grams: float,
    horizon_end: float,
    target: float,
    terminal_target: float,
    percentile: float,
) -> Tuple[bool, float, float]:
    """Speculatively add a drink, simulate, return (feasible, p_peak, p_final)."""
    snap = intake.snapshot()
    intake.add_event(current_t, duration_hr, grams, drink.ka_hr, drink.name)
    y_hyp = expand_state(y_ens, 1)
    peaks, finals = simulate_summary(y_hyp, current_t, horizon_end, params, intake)
    intake.restore(snap)
    return _check_feasibility(peaks, finals, target, terminal_target, percentile)


def _pick_discrete_drink(
    current_t: float,
    y_ens: np.ndarray,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
    menu: List[DrinkType],
    style: str,
    target: float,
    terminal_target: float,
    horizon_end: float,
    percentile: float,
) -> Optional[Tuple[DrinkType, float]]:
    """
    Returns (drink, duration_hr) to order, or None if nothing is feasible.

    Strategy:
      1. Test each drink at the user's preferred style pace.
      2. If any fits, pick the one with highest alcohol content.
      3. Otherwise, find the drink with the lowest predicted peak and
         binary-search for the minimum safe pacing duration.
    """
    style_mult = _discrete_style_multiplier(style)
    pref_results: List[Dict[str, Any]] = []

    for drink in menu:
        base_dur_hr = max((drink.natural_sip_min * style_mult) / 60.0,
                          0.5 / 60.0)  # 30-second floor
        ok, p_peak, p_final = _evaluate_candidate(
            current_t, y_ens, params, intake,
            drink, base_dur_hr, drink.grams_alcohol,
            horizon_end, target, terminal_target, percentile,
        )
        pref_results.append({
            "drink": drink, "dur_hr": base_dur_hr,
            "p_peak": p_peak, "p_final": p_final, "feasible": ok,
        })

    feasible = [r for r in pref_results if r["feasible"]]
    if feasible:
        best = max(feasible, key=lambda r: r["drink"].grams_alcohol)
        return best["drink"], best["dur_hr"]

    # None fit at preferred pace — try pacing out the most promising ones.
    ranked = sorted(pref_results, key=lambda r: r["p_peak"])
    for cand in ranked:
        drink = cand["drink"]
        low_dur, high_dur = cand["dur_hr"], 1.5   # ceiling: 90 min per drink
        best_dur: Optional[float] = None
        for _ in range(7):
            mid_dur = 0.5 * (low_dur + high_dur)
            ok, _, _ = _evaluate_candidate(
                current_t, y_ens, params, intake,
                drink, mid_dur, drink.grams_alcohol,
                horizon_end, target, terminal_target, percentile,
            )
            if ok:
                best_dur = mid_dur
                high_dur = mid_dur
            else:
                low_dur = mid_dur
        if best_dur is not None:
            return drink, best_dur

    return None


# ---------------------------------------------------------------------------
# Continuous-mode pour selection
# ---------------------------------------------------------------------------

def _any_pour_active(current_t: float, intake: IntakeQueue, margin: float = 0.0) -> bool:
    """Is there a drink still being consumed at time current_t?"""
    for ev in intake.events:
        if ev["start"] <= current_t + margin < ev["end"]:
            return True
    return False


def _pick_continuous_pour(
    current_t: float,
    y_ens: np.ndarray,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
    menu: List[DrinkType],
    target: float,
    terminal_target: float,
    horizon_end: float,
    percentile: float,
    dt_control_hr: float,
    min_servings_to_pour: float = 0.3,
) -> Optional[Tuple[DrinkType, float, float]]:
    """
    Returns (drink, grams, duration_hr), or None.

    One serving maximum per decision (no double-fisting). Duration follows
    the drink's natural sip pace, so a beer pour will span multiple dt_control
    windows — subsequent decisions see the active pour and wait.
    """
    best: Optional[Tuple[DrinkType, float, float]] = None

    for drink in menu:
        max_grams = drink.grams_alcohol   # one full serving cap

        low_g, high_g = 0.0, max_grams
        best_g = 0.0
        best_dur_hr = 0.0
        for _ in range(9):
            mid_g = 0.5 * (low_g + high_g)
            servings = mid_g / drink.grams_alcohol
            dur_hr = max(servings * drink.natural_sip_min / 60.0, 1e-6)

            ok, _, _ = _evaluate_candidate(
                current_t, y_ens, params, intake,
                drink, dur_hr, mid_g,
                horizon_end, target, terminal_target, percentile,
            )
            if ok:
                best_g = mid_g
                best_dur_hr = dur_hr
                low_g = mid_g
            else:
                high_g = mid_g

        if best_g >= min_servings_to_pour * drink.grams_alcohol:
            if best is None or best_g > best[1]:
                best = (drink, best_g, best_dur_hr)

    return best


# ---------------------------------------------------------------------------
# Top-level schedule generator
# ---------------------------------------------------------------------------

def generate_schedule(
    profile: UserProfile,
    itinerary: List[Dict[str, Any]],
    drink_menu: List[DrinkType],
    *,
    target_bac: float = 0.08,
    terminal_target: float = 0.02,
    terminal_window_hr: float = 2.0,
    n_mc_samples: int = 100,
    percentile: float = 90.0,
    dt_control_min: float = 15.0,
    snacks: Optional[List[Tuple[float, str]]] = None,
    start_datetime: Optional[Any] = None,
    rng_seed: int = 42,
    verbose: bool = True,
) -> Dict[str, Any]:
    """
    Top-level entry point. Returns a dict with:
        t          : (T,)  time axis in hours
        bac_p10    : (T,)  10th-percentile BAC trajectory
        bac_p50    : (T,)  median BAC trajectory
        bac_p90    : (T,)  90th-percentile BAC trajectory
        bac_all    : (T, N)  full ensemble traces
        stomach_p50: (T,)
        actions    : list of action-log entries (drinks and snacks)
        itinerary  : echoed input
        profile    : echoed input
        subject    : point-estimate SubjectBiology
        target/terminal_target/percentile: echoed inputs
        start_datetime: echoed input
    """
    # ----- setup
    rng = np.random.default_rng(rng_seed)
    subject = build_subject(profile)
    params = sample_subject_params(subject, n_mc_samples, rng)

    dt_control = dt_control_min / 60.0
    total_duration = float(sum(p["duration"] for p in itinerary))
    horizon_end_global = total_duration + terminal_window_hr

    # Initial state: 0 events, B=0, F=F0
    F0 = initial_food_buffer(profile, subject)
    y_ens = np.zeros((n_mc_samples, 2))
    y_ens[:, 1] = F0

    intake = IntakeQueue()
    snacks_sorted = sorted(snacks or [], key=lambda s: s[0])
    snack_idx = 0

    action_log: List[Dict[str, Any]] = []

    # ----- history
    t_hist: List[float] = [0.0]
    bac_hist: List[np.ndarray] = [
        np.maximum(y_ens[:, 0], 0.0) / params["Vd"] / 10.0
    ]
    stomach_hist: List[np.ndarray] = [np.zeros(n_mc_samples)]

    def _log(msg: str) -> None:
        if verbose:
            print(msg)

    _log(f"🧠 BAC Scheduler v3 — controller starting")
    _log(f"   subject: {profile.sex}, {profile.weight_kg:.0f}kg, "
         f"{profile.age_years:.0f}y, tolerance={profile.tolerance}")
    _log(f"   Vd={subject.Vd_L:.1f} L, Vmax={subject.Vmax_g_per_hr:.2f} g/hr, "
         f"first-pass={subject.first_pass_fraction:.2f}")
    _log(f"   target peak BAC (p{percentile:.0f}): {target_bac:.3f}%")
    _log(f"   terminal target BAC at T+{total_duration+terminal_window_hr:.1f}h: "
         f"{terminal_target:.3f}%")
    _log(f"   initial food buffer: {F0:.2f}\n")

    # ----- main loop
    t = 0.0
    phase_start_t = 0.0

    for phase in itinerary:
        phase_name = phase["name"]
        phase_dur = float(phase["duration"])
        mode = phase.get("mode", "zero")
        style = phase.get("style", "marathoner")
        phase_end_t = phase_start_t + phase_dur

        while t < phase_end_t - 1e-9:
            step_end = min(t + dt_control, phase_end_t)

            # Apply any snacks that fall in [t, step_end)
            while (snack_idx < len(snacks_sorted)
                   and snacks_sorted[snack_idx][0] < step_end):
                snack_t, snack_size = snacks_sorted[snack_idx]
                bump = MEAL_SIZE_BUFFER.get(snack_size, 0.3)
                y_ens[:, -1] += bump
                action_log.append({
                    "t": snack_t, "phase": phase_name, "kind": "snack",
                    "msg": f"Eat {snack_size} snack (+{bump:.1f} food buffer)",
                })
                snack_idx += 1

            # Decision
            if mode == "zero":
                pass
            elif _any_pour_active(t, intake):
                # a drink is still in progress; don't stack another on top
                pass
            elif mode == "continuous":
                res = _pick_continuous_pour(
                    t, y_ens, params, intake, drink_menu,
                    target_bac, terminal_target, horizon_end_global,
                    percentile, dt_control_hr=dt_control,
                )
                if res is not None:
                    drink, grams, dur_hr = res
                    intake.add_event(t, dur_hr, grams, drink.ka_hr, drink.name)
                    y_ens = expand_state(y_ens, 1)
                    servings = grams / drink.grams_alcohol
                    std_drinks = grams / 14.0
                    action_log.append({
                        "t": t, "phase": phase_name, "kind": "drink",
                        "drink": drink.name,
                        "grams": grams, "servings": servings,
                        "std_drinks": std_drinks,
                        "dur_min": dur_hr * 60.0,
                        "msg": (f"Pour {servings:.2f}× {drink.name} "
                                f"({std_drinks:.1f} std), sip "
                                f"~{int(round(dur_hr*60))} min"),
                    })
            elif mode == "discrete":
                res = _pick_discrete_drink(
                    t, y_ens, params, intake, drink_menu, style,
                    target_bac, terminal_target, horizon_end_global,
                    percentile,
                )
                if res is not None:
                    drink, dur_hr = res
                    intake.add_event(t, dur_hr, drink.grams_alcohol,
                                     drink.ka_hr, drink.name)
                    y_ens = expand_state(y_ens, 1)
                    action_log.append({
                        "t": t, "phase": phase_name, "kind": "drink",
                        "drink": drink.name,
                        "grams": drink.grams_alcohol, "servings": 1.0,
                        "std_drinks": drink.standard_drinks,
                        "dur_min": dur_hr * 60.0,
                        "msg": (f"Order 1× {drink.name} "
                                f"({drink.standard_drinks:.1f} std), "
                                f"drink over {int(round(dur_hr*60))} min "
                                f"+ water"),
                    })
            else:
                raise ValueError(f"Unknown mode {mode!r} in phase {phase_name!r}")

            # Advance state by this dt_control block (or remainder of phase)
            y_ens, t_step, bac_step, stomach_step = simulate_with_history(
                y_ens, t, step_end, params, intake,
            )
            t_hist.extend(t_step[1:].tolist())
            for i in range(1, len(t_step)):
                bac_hist.append(bac_step[i])
                stomach_hist.append(stomach_step[i])

            t = step_end

        phase_start_t = phase_end_t

    # Continue through terminal window
    if terminal_window_hr > 0:
        y_ens, t_step, bac_step, stomach_step = simulate_with_history(
            y_ens, t, total_duration + terminal_window_hr,
            params, intake,
        )
        t_hist.extend(t_step[1:].tolist())
        for i in range(1, len(t_step)):
            bac_hist.append(bac_step[i])
            stomach_hist.append(stomach_step[i])

    t_arr = np.array(t_hist)
    bac_arr = np.stack(bac_hist)       # (T, N)
    stomach_arr = np.stack(stomach_hist)

    result: Dict[str, Any] = {
        "t":            t_arr,
        "bac_p10":      np.percentile(bac_arr, 10, axis=1),
        "bac_p50":      np.percentile(bac_arr, 50, axis=1),
        "bac_p90":      np.percentile(bac_arr, 90, axis=1),
        "bac_all":      bac_arr,
        "stomach_p50":  np.percentile(stomach_arr, 50, axis=1),
        "actions":      action_log,
        "itinerary":    itinerary,
        "profile":      profile,
        "subject":      subject,
        "target":       target_bac,
        "terminal_target": terminal_target,
        "percentile":   percentile,
        "start_datetime": start_datetime,
        "n_mc_samples": n_mc_samples,
    }
    return result
