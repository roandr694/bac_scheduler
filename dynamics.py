"""
Vectorized dynamics for Monte Carlo ensemble simulation.

State layout (per MC sample): y = [S_0, S_1, ..., S_{n-1}, B, F]
  S_i : grams of alcohol in the i-th drink's stomach compartment
  B   : grams of alcohol in blood
  F   : dimensionless food buffer in stomach

We keep one stomach compartment per drink so that each drink's own ka
applies exclusively to its own mass — this is exact rather than an
averaged approximation, and it matters when a session mixes beer
(slow absorption) with shots (fast absorption).

Batched over N Monte Carlo samples: y_ensemble has shape (N, n_events + 2).
"""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

if __package__:
    from .drinks import IntakeQueue
else:
    from drinks import IntakeQueue


def expand_state(y: np.ndarray, k_new_events: int = 1) -> np.ndarray:
    """
    Add k_new_events stomach compartments (all starting at 0) before the
    B and F columns. Works for both 1D and 2D (batched) arrays.
    """
    if k_new_events <= 0:
        return y
    if y.ndim == 1:
        n_old = y.shape[0] - 2
        new = np.zeros(y.shape[0] + k_new_events)
        new[:n_old] = y[:n_old]
        new[-2:]   = y[-2:]
        return new
    # 2D (N, n_state)
    n_samples, n_state = y.shape
    n_old = n_state - 2
    new = np.zeros((n_samples, n_state + k_new_events))
    new[:, :n_old] = y[:, :n_old]
    new[:, -2:]    = y[:, -2:]
    return new


def rhs_batched(
    t: float,
    y: np.ndarray,        # shape (N, n_events + 2)
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
) -> np.ndarray:
    """Time derivative for all N MC samples simultaneously."""
    n_events = len(intake)
    N = y.shape[0]

    # Split state
    if n_events > 0:
        S = y[:, :n_events]            # (N, n_events)
    else:
        S = np.zeros((N, 0))
    B = y[:, n_events]                 # (N,)
    F = y[:, n_events + 1]             # (N,)

    Vd         = params["Vd"]
    Vmax       = params["Vmax"]
    Km         = params["Km"]
    first_pass = params["first_pass"]
    food_gain  = params["food_gain"]
    food_rate  = params["food_rate"]

    # Elimination (Michaelis-Menten on blood concentration)
    B_pos = np.maximum(B, 0.0)
    C = B_pos / Vd
    elim = Vmax * C / (Km + C)

    # Food-modulated absorption multiplier, per sample
    ka_mod = 1.0 / (1.0 + food_gain * np.maximum(F, 0.0))  # (N,)

    if n_events > 0:
        starts, ends, rates, kas = intake.arrays()
        # Active pours at time t (same across samples — the schedule is shared)
        active_mask = (starts <= t) & (t < ends)
        pour = np.where(active_mask, rates, 0.0)         # (n_events,)

        # Per-sample, per-drink effective ka and absorption
        ka_eff = kas[None, :] * ka_mod[:, None]           # (N, n_events)
        S_pos = np.maximum(S, 0.0)
        absorb = ka_eff * S_pos                           # (N, n_events)

        dS = pour[None, :] - absorb                       # (N, n_events)
        total_absorbed = absorb.sum(axis=1)               # (N,)
    else:
        dS = np.zeros((N, 0))
        total_absorbed = np.zeros(N)

    dB = total_absorbed * (1.0 - first_pass) - elim       # (N,)
    dF = -food_rate * F                                   # (N,)

    out = np.empty_like(y)
    if n_events > 0:
        out[:, :n_events] = dS
    out[:, n_events]     = dB
    out[:, n_events + 1] = dF
    return out


def rk4_step(
    t: float,
    y: np.ndarray,
    dt: float,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
) -> np.ndarray:
    # RK4 assumes a smooth RHS. Split the step at every change of intake
    # and evaluate the piecewise-constant forcing inside each interval.
    starts, ends, _, _ = intake.arrays()
    boundaries = sorted({value for times in (starts, ends) for value in times
                         if t < value < t + dt})
    start = t
    for end in [*boundaries, t + dt]:
        h = end - start
        midpoint = start + h / 2
        k1 = rhs_batched(midpoint, y, params, intake)
        k2 = rhs_batched(midpoint, y + h / 2 * k1, params, intake)
        k3 = rhs_batched(midpoint, y + h / 2 * k2, params, intake)
        k4 = rhs_batched(midpoint, y + h * k3, params, intake)
        y = y + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        start = end
    return y


# ---------------------------------------------------------------------------
# Simulation entry points
# ---------------------------------------------------------------------------

def simulate_summary(
    y0: np.ndarray,               # (N, n_state)
    t_start: float,
    t_end: float,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
    dt: float = 1.0 / 60.0,       # 1-min step — accurate and still fast
) -> Tuple[np.ndarray, np.ndarray]:
    """Simulate without recording; return (peak_bac, bac_at_end) per sample."""
    n_events = len(intake)
    Vd = params["Vd"]

    y = y0.copy()
    peak = np.maximum(y[:, n_events] / Vd / 10.0, 0.0)

    t = t_start
    while t < t_end - 1e-9:
        step = min(dt, t_end - t)
        y = rk4_step(t, y, step, params, intake)
        t += step
        bac = np.maximum(y[:, n_events], 0.0) / Vd / 10.0
        peak = np.maximum(peak, bac)

    bac_final = np.maximum(y[:, n_events], 0.0) / Vd / 10.0
    return peak, bac_final


def simulate_with_history(
    y0: np.ndarray,
    t_start: float,
    t_end: float,
    params: Dict[str, np.ndarray],
    intake: IntakeQueue,
    dt: float = 1.0 / 60.0,       # aligned with summary for consistency
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Simulate and record BAC and total stomach mass at every integration step.
    Returns (y_final, t_hist (T,), bac_hist (T, N), stomach_hist (T, N)).
    """
    n_events = len(intake)
    Vd = params["Vd"]

    y = y0.copy()
    t_hist = [t_start]
    bac_hist = [np.maximum(y[:, n_events], 0.0) / Vd / 10.0]
    stomach_hist = [y[:, :n_events].sum(axis=1) if n_events > 0
                    else np.zeros(y.shape[0])]

    t = t_start
    while t < t_end - 1e-9:
        step = min(dt, t_end - t)
        y = rk4_step(t, y, step, params, intake)
        t += step
        t_hist.append(t)
        bac_hist.append(np.maximum(y[:, n_events], 0.0) / Vd / 10.0)
        stomach_hist.append(y[:, :n_events].sum(axis=1) if n_events > 0
                            else np.zeros(y.shape[0]))

    return y, np.array(t_hist), np.stack(bac_hist), np.stack(stomach_hist)
