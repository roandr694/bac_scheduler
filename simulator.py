"""Fixed-schedule simulation built on the shared dynamics engine."""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

if __package__:
    from .drinks import IntakeQueue
    from .dynamics import simulate_with_history
    from .schedule import Schedule
else:
    from drinks import IntakeQueue
    from dynamics import simulate_with_history
    from schedule import Schedule


def schedule_to_intake(schedule: Schedule) -> IntakeQueue:
    """Convert a Schedule into an IntakeQueue for the ODE."""
    iq = IntakeQueue()
    for ev in schedule.events:
        iq.add_event(
            start_t=ev.t_start,
            duration_hr=ev.duration_hr,
            grams=ev.grams,
            ka_hr=ev.drink.ka_hr,
            drink_name=ev.drink.name,
        )
    return iq


def simulate_schedule(
    schedule: Schedule,
    params: Dict[str, np.ndarray],
    initial_food: float,
    t_end: float,
    dt: float = 1.0 / 60.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Simulate a fixed schedule across the MC ensemble.

    Returns (t_hist, bac_hist) where bac_hist has shape (T, N).
    """
    intake = schedule_to_intake(schedule)
    n_events = len(intake)
    N = len(params["Vd"])

    # Build initial state: one stomach compartment per drink + B + F
    y = np.zeros((N, n_events + 2))
    y[:, -1] = initial_food

    _, t_hist, bac_hist, _ = simulate_with_history(
        y, 0.0, t_end, params, intake, dt=dt,
    )
    return t_hist, bac_hist


def summarize_trajectory(
    t: np.ndarray,
    bac: np.ndarray,      # (T, N)
    percentile: float = 90.0,
) -> Dict[str, float]:
    """Scalar summary used for constraint checks and reporting."""
    p_band = np.percentile(bac, percentile, axis=1)
    peak = float(p_band.max())
    final = float(p_band[-1])
    return {"peak_pN": peak, "final_pN": final, "trace_pN": p_band}
