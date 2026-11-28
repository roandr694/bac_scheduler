"""
Global optimizer: CMA-ES search over drink schedules.

The optimizer's job:
  1. Given a TargetTrajectory (what BAC the user wants over time)
  2. Search over drinking schedules (what / how much / how fast / when)
  3. Find the schedule whose simulated BAC best tracks the target
  4. Subject to hard safety constraints (p90 peak ≤ ceiling, p90 terminal ≤ target)
  5. With soft regularizers (fewer drinks, smoother trajectory)

The fitness function is NOISY because the MC ensemble has finite samples.
We mitigate this with common random numbers: every candidate in a generation
is evaluated with the same ensemble, so differences are pure signal.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import warnings

import numpy as np

if __package__:
    from .biology import UserProfile, build_subject, sample_subject_params, initial_food_buffer
    from .drinks import DrinkType
    from .schedule import (
        Schedule, build_slot_specs, encode_bounds, decode_schedule,
    )
    from .simulator import simulate_schedule, summarize_trajectory
    from .trajectories import TargetTrajectory
else:
    from biology import UserProfile, build_subject, sample_subject_params, initial_food_buffer
    from drinks import DrinkType
    from schedule import (
        Schedule, build_slot_specs, encode_bounds, decode_schedule,
    )
    from simulator import simulate_schedule, summarize_trajectory
    from trajectories import TargetTrajectory


# ---------------------------------------------------------------------------
# Fitness function
# ---------------------------------------------------------------------------

def compute_fitness(
    schedule: Schedule,
    params: Dict[str, np.ndarray],
    initial_food: float,
    target: TargetTrajectory,
    t_end: float,
    safety_ceiling: float,
    terminal_target: Optional[float],
    percentile: float,
    lambda_drinks: float,
    lambda_smooth: float,
    enforce_terminal: bool = True,
    *, simulation=None,
) -> Tuple[float, Dict[str, float]]:
    """
    Score a schedule. Lower is better.

    Components:
      tracking_err  : sum over t of w(t) * (p50_BAC(t) - target(t))^2
      peak_violation : hinge(p90_peak - safety_ceiling), quadratic penalty
      terminal_violation : optional hinge(p90_final - terminal_target), quadratic penalty
      drinks_penalty : lambda_drinks * n_drinks
      smoothness_penalty : lambda_smooth * sum(|bac[t+1] - bac[t]|)
    """
    t_sim, bac_sim = simulation if simulation is not None else simulate_schedule(schedule, params, initial_food, t_end)
    summary = summarize_trajectory(t_sim, bac_sim, percentile)
    p_peak = summary["peak_pN"]
    p_final = summary["final_pN"]

    # Median trace for tracking (less noisy than p90)
    p50_trace = np.percentile(bac_sim, 50, axis=1)

    # Sample target curve onto the simulation time axis
    target_bac, target_w = target.sample(t_sim)

    # Tracking error (weighted squared deviation)
    # Normalized so that w(t)=1 for full-attention moments and 1% BAC diff = 1 unit
    err_per_t = target_w * ((p50_trace - target_bac) * 100.0) ** 2
    # Integrate over time via trapezoidal rule
    tracking_err = float(np.trapezoid(err_per_t, t_sim))

    # Constraint violations — quadratic hinge. Big multiplier.
    peak_excess = max(0.0, p_peak - safety_ceiling)
    peak_violation = 1e5 * (peak_excess * 100.0) ** 2
    if terminal_target is not None and enforce_terminal:
        terminal_excess = max(0.0, p_final - terminal_target)
        terminal_violation = 1e5 * (terminal_excess * 100.0) ** 2
    else:
        terminal_violation = 0.0

    # Regularizers
    drinks_penalty = lambda_drinks * len(schedule)
    if len(p50_trace) > 1:
        smoothness_penalty = lambda_smooth * float(
            np.sum(np.abs(np.diff(p50_trace)) * 100.0)
        )
    else:
        smoothness_penalty = 0.0

    fitness = (tracking_err
               + peak_violation + terminal_violation
               + drinks_penalty
               + smoothness_penalty)

    diagnostics = {
        "fitness": fitness,
        "tracking_err": tracking_err,
        "peak_violation": peak_violation,
        "terminal_violation": terminal_violation,
        "drinks_penalty": drinks_penalty,
        "smoothness_penalty": smoothness_penalty,
        "p_peak": p_peak,
        "p_final": p_final,
        "n_drinks": len(schedule),
        "total_std": schedule.total_std_drinks(),
    }
    return fitness, diagnostics


# ---------------------------------------------------------------------------
# Optimizer
# ---------------------------------------------------------------------------

def optimize_schedule(
    profile: UserProfile,
    itinerary: List[Dict[str, Any]],
    drink_menu: List[DrinkType],
    target: TargetTrajectory,
    *,
    # Safety
    safety_ceiling: float = 0.15,
    terminal_target: Optional[float] = 0.02,
    terminal_window_hr: float = 2.0,
    enforce_terminal: bool = True,
    percentile: float = 90.0,
    # Regularizers
    lambda_drinks: float = 0.5,
    lambda_smooth: float = 0.05,
    # MC settings
    n_mc_samples: int = 60,
    # Optimizer settings
    dt_slot_min: float = 15.0,
    sigma0: float = 1.0,
    max_iters: int = 80,
    popsize: Optional[int] = None,
    rng_seed: int = 42,
    verbose: bool = True,
    # Continuous-mode pour size range
    min_grams_frac: float = 0.3,
    max_grams_frac: float = 2.0,
) -> Dict[str, Any]:
    """
    Run CMA-ES to find the best schedule matching `target`.

    Returns a dict with the winning Schedule, its simulated trajectory at
    full resolution, diagnostics, and the optimizer's history.
    """
    try:
        import cma
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError(
            "The 'cma' package is required to run optimize_schedule. "
            "Install project dependencies with 'pip install -r requirements.txt'."
        ) from exc

    if safety_ceiling < 0 or (terminal_target is not None and terminal_target < 0):
        raise ValueError("BAC bounds must be nonnegative.")
    rng = np.random.default_rng(rng_seed)

    # Biology
    subject = build_subject(profile)
    params = sample_subject_params(subject, n_mc_samples, rng)
    F0 = initial_food_buffer(profile, subject)

    # Slot structure
    slots = build_slot_specs(itinerary, drink_menu, dt_slot_min)
    if not slots:
        raise ValueError("Itinerary produces zero slots.")

    lower, upper, K, vps = encode_bounds(slots)
    x0 = 0.5 * (lower + upper)

    # Warm-start: set fire_logit so initial P(drink) roughly tracks where
    # the target curve is above half its peak. Otherwise CMA-ES takes many
    # generations to discover that mid-night slots should fire.
    target_peak = float(target.bac.max())
    for i, slot in enumerate(slots):
        if slot.mode == "zero":
            x0[i * vps] = -6.0
            continue
        slot_mid = 0.5 * (slot.t_start + slot.t_end)
        target_here, _ = target.sample(np.array([slot_mid]))
        target_val = float(target_here[0])
        # Moderate logit when target is high, negative when target is low
        if target_peak > 1e-6:
            frac = target_val / target_peak
            x0[i * vps] = -1.5 + 3.0 * frac   # range: -1.5 (P~0.18) to 1.5 (P~0.82)
        else:
            x0[i * vps] = -1.5

    total_duration = sum(p["duration"] for p in itinerary)
    t_end = total_duration + terminal_window_hr

    # CMA-ES options
    # Default popsize for 180-dim is ~19; we bump it to give more samples
    # per generation for better covariance estimation in this noisy search.
    default_popsize = 4 + int(3 * np.log(len(x0)))
    effective_popsize = popsize if popsize is not None else max(24, default_popsize)

    opts = {
        "bounds": [lower.tolist(), upper.tolist()],
        "maxiter": max_iters,
        "seed": rng_seed,
        "verbose": -9 if not verbose else 0,
        "tolfun": 1e-4,
        "tolx": 1e-4,
        "popsize": effective_popsize,
    }

    es = cma.CMAEvolutionStrategy(x0, sigma0, opts)

    history = []
    best_x = lower.copy()
    leaders = []
    best_fit = np.inf
    best_diagnostics: Dict[str, float] = {}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")

        while not es.stop():
            xs = es.ask()
            fits = []
            for x in xs:
                x = np.asarray(x)
                sched = decode_schedule(
                    x, slots, K, vps,
                    min_grams_frac=min_grams_frac,
                    max_grams_frac=max_grams_frac,
                )
                fit, diag = compute_fitness(
                    sched, params, F0, target, t_end,
                    safety_ceiling=safety_ceiling,
                    terminal_target=terminal_target,
                    percentile=percentile,
                    lambda_drinks=lambda_drinks,
                    lambda_smooth=lambda_smooth,
                    enforce_terminal=enforce_terminal,
                )
                fits.append(fit)
                if fit < best_fit:
                    best_fit = fit
                    best_x = x.copy()
                    best_diagnostics = diag

            leaders.append((min(fits), np.asarray(xs[int(np.argmin(fits))]).copy()))
            es.tell(xs, fits)

            history.append({
                "iter": es.countiter,
                "best_fit": best_fit,
                "gen_best": float(min(fits)),
                "gen_mean": float(np.mean(fits)),
            })

            if verbose and es.countiter % 10 == 0:
                print(f"  iter {es.countiter:3d}  "
                      f"best={best_fit:.2f}  "
                      f"drinks={best_diagnostics.get('n_drinks','?')}  "
                      f"peak={best_diagnostics.get('p_peak',0):.4f}  "
                      f"final={best_diagnostics.get('p_final',0):.4f}")

    # Compare generation leaders and the feasible zero-intake baseline using
    # the same independent ensemble returned to the caller.
    verif_params = sample_subject_params(subject, 100, np.random.default_rng(rng_seed + 1))
    best_verified = np.inf
    seen = set()
    for x in [lower, best_x, *(x for _, x in sorted(leaders, key=lambda entry: entry[0])[:12])]:
        key = x.tobytes()
        if key in seen:
            continue
        seen.add(key)
        candidate = decode_schedule(x, slots, K, vps, min_grams_frac, max_grams_frac)
        simulation = simulate_schedule(candidate, verif_params, F0, t_end)
        fit, diag = compute_fitness(candidate, verif_params, F0, target, t_end, safety_ceiling,
                                    terminal_target, percentile, lambda_drinks, lambda_smooth,
                                    enforce_terminal, simulation=simulation)
        if diag["peak_violation"] == 0 and diag["terminal_violation"] == 0 and fit < best_verified:
            best_verified, best_schedule, best_diagnostics = fit, candidate, diag
            t_final, bac_final = simulation

    return {
        "schedule": best_schedule,
        "t": t_final,
        "bac_all": bac_final,
        "bac_p10": np.percentile(bac_final, 10, axis=1),
        "bac_p50": np.percentile(bac_final, 50, axis=1),
        "bac_p90": np.percentile(bac_final, 90, axis=1),
        "target_trajectory": target,
        "diagnostics": best_diagnostics,
        "history": history,
        "profile": profile,
        "subject": subject,
        "itinerary": itinerary,
        "target_level": float(target.bac.max()),
        "safety_ceiling": safety_ceiling,
        "terminal_target": terminal_target,
        "terminal_enforced": enforce_terminal and terminal_target is not None,
        "percentile": percentile,
        # Label carried through from the target curve (always "custom").
        "preset": getattr(target, "name", "custom"),
        "preset_description": target.description,
    }
