"""
BAC Scheduler

A CMA-ES-based optimizer that searches over drinking schedules to match a
user-drawn BAC trajectory, subject to Monte Carlo safety constraints.

The user expresses intent as a single adjustable BAC curve (anchors they
drag in the web editor). There are no preset "night shapes" — the curve is
the intent.

Architecture:
  biology.py        User profile, body composition, MC parameter sampling
  drinks.py         Drink types, intake queue
  dynamics.py       Shared batched ODE and RK4 integration
  simulator.py      Schedule-to-dynamics adapter
  schedule.py       Schedule representation + CMA-ES encoding
  trajectories.py   TargetTrajectory + anchor-based curve builder
  feasibility.py    Closed-form achievability diagnostics
  optimizer.py      CMA-ES-based schedule optimization
  stage4/           Flask web editor — the primary interface

Public API:
  UserProfile, DRINK_PRESETS, DrinkType
  TargetTrajectory, target_from_anchors
  analyze_feasibility, FeasibilityReport
  optimize_schedule
"""

from .biology import UserProfile, build_subject, sample_subject_params, initial_food_buffer
from .drinks import DRINK_PRESETS, DrinkType
from .trajectories import TargetTrajectory, target_from_anchors
from .feasibility import analyze_feasibility, FeasibilityReport
from .optimizer import optimize_schedule
from .planner import run_planner

__all__ = [
    "UserProfile", "build_subject", "sample_subject_params", "initial_food_buffer",
    "DRINK_PRESETS", "DrinkType",
    "TargetTrajectory", "target_from_anchors",
    "analyze_feasibility", "FeasibilityReport",
    "optimize_schedule", "run_planner",
]
