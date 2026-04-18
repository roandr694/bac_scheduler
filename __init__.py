"""
BAC Scheduler v4

A pharmacokinetic optimizer for planning a night's drinking against a peak
BAC target, with Monte Carlo uncertainty, terminal-sobriety constraint,
per-drink absorption, food effects, and body-composition personalization.

Public API:
    UserProfile         - user input dataclass
    DRINK_PRESETS       - dict of DrinkType presets (beer, wine, shot, ...)
    DrinkType           - beverage class
    generate_schedule   - top-level optimizer
    format_schedule     - text summary of the plan
    risk_summary        - peak BAC, time-to-sober, risk zones
    sensitivity_analysis - what-if scenarios
    export_ics          - calendar export
    plot_night          - matplotlib plot with uncertainty bands
"""

from biology import (
    UserProfile,
    SubjectBiology,
    build_subject,
    initial_food_buffer,
)
from drinks import DrinkType, DRINK_PRESETS, IntakeQueue
from controller import generate_schedule
from reporting import (
    format_schedule,
    risk_summary,
    sensitivity_analysis,
    export_ics,
    time_in_zones,
    time_to_threshold,
)
from plotting import plot_night

__all__ = [
    "UserProfile", "SubjectBiology", "build_subject", "initial_food_buffer",
    "DrinkType", "DRINK_PRESETS", "IntakeQueue",
    "generate_schedule",
    "format_schedule", "risk_summary", "sensitivity_analysis",
    "export_ics", "time_in_zones", "time_to_threshold",
    "plot_night",
]
