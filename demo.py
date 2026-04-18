"""
Runnable example. From the parent directory of `bac_scheduler/`:

    python -m bac_scheduler.demo

Prints the optimized schedule, a risk summary, and a sensitivity panel,
and saves a plot.
"""

from __future__ import annotations

from datetime import datetime

from biology import UserProfile
from drinks import DRINK_PRESETS
from controller import generate_schedule
from reporting import format_schedule, risk_summary, sensitivity_analysis
from plotting import plot_night


def run_demo(
    save_plot_path: str = "bac_schedule.png",
    target_bac: float = 0.15,
) -> dict:
    profile = UserProfile(
        sex="male",
        weight_kg=75.0,
        height_cm=178.0,
        age_years=30.0,
        tolerance="moderate",
        meal_size="medium",
        meal_composition="balanced",
        hours_since_meal=2.0,
    )

    itinerary = [
        {"name": "Pregame",   "duration": 1.5, "mode": "continuous"},
        {"name": "Uber",      "duration": 0.5, "mode": "zero"},
        {"name": "Nightclub", "duration": 3.0, "mode": "discrete",
         "style": "sprinter"},
    ]

    drink_menu = list(DRINK_PRESETS.values())

    start_dt = datetime(2026, 4, 17, 20, 0)  # 20:00 start

    result = generate_schedule(
        profile=profile,
        itinerary=itinerary,
        drink_menu=drink_menu,
        target_bac=target_bac,
        terminal_target=0.08,
        terminal_window_hr=2.0,
        n_mc_samples=100,
        percentile=90,
        dt_control_min=15,
        snacks=None,
        start_datetime=start_dt,
        rng_seed=42,
        verbose=True,
    )

    print(format_schedule(result))
    print(risk_summary(result))
    print(sensitivity_analysis(
        result, profile, itinerary, drink_menu,
        target_bac=target_bac,
        terminal_target=0.08,
        terminal_window_hr=2.0,
        n_mc_samples=60,          # lower for scenario speed
        percentile=90,
        dt_control_min=15,
        start_datetime=start_dt,
        rng_seed=42,
    ))

    if save_plot_path:
        plot_night(result, save_path=save_plot_path, show=False)
        print(f"\n📊 Plot saved to {save_plot_path}")

    return result


if __name__ == "__main__":
    run_demo()
