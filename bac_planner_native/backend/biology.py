"""
Biological model: body composition, metabolism, Monte Carlo parameter sampling.

Exposes:
    UserProfile            - user-facing inputs (sex, weight, height, age, tolerance, meal)
    SubjectBiology         - derived PK parameters used by the ODE
    build_subject()        - UserProfile -> SubjectBiology (deterministic point estimate)
    sample_subject_params  - produces N-sample parameter dict for Monte Carlo
    initial_food_buffer    - pre-existing food at T=0 given pre-party meal
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Dict, Any

import numpy as np


# ----- Categorical inputs ---------------------------------------------------

Sex = Literal["male", "female"]
MealSize = Literal["none", "snack", "small", "medium", "large"]
MealComposition = Literal["carb_heavy", "balanced", "fat_or_protein_heavy"]
ToleranceLevel = Literal["occasional", "moderate", "heavy", "chronic"]

# Initial stomach-food "buffer" (arbitrary units, used to slow ka)
MEAL_SIZE_BUFFER: Dict[str, float] = {
    "none": 0.0,
    "snack": 0.3,
    "small": 0.6,
    "medium": 1.0,
    "large": 1.5,
}

# Fat slows gastric emptying substantially; carbs empty fastest.
MEAL_COMPOSITION_RATE_MULT: Dict[str, float] = {
    "carb_heavy": 1.2,
    "balanced": 1.0,
    "fat_or_protein_heavy": 0.6,
}

# MEOS induction bumps Vmax in chronic drinkers. Behavioral tolerance is not
# captured by this alone — a chronic drinker will metabolize faster but the
# subjective-effects curve also shifts. We warn about this in the report.
TOLERANCE_VMAX_MULT: Dict[str, float] = {
    "occasional": 1.00,
    "moderate":   1.15,
    "heavy":      1.30,
    "chronic":    1.45,
}

# Gastric first-pass metabolism: women have less gastric ADH.
# Fasted state largely eliminates first-pass (food is absent -> fast emptying
# -> less residence time for gastric ADH to work).
FIRST_PASS_BASE: Dict[str, float] = {"male": 0.12, "female": 0.04}


# ----- User profile ---------------------------------------------------------

@dataclass
class UserProfile:
    sex: Sex = "male"
    weight_kg: float = 75.0
    height_cm: float = 178.0
    age_years: float = 30.0
    tolerance: ToleranceLevel = "moderate"

    # Pre-drinking meal
    meal_size: MealSize = "medium"
    meal_composition: MealComposition = "balanced"
    hours_since_meal: float = 2.0

    def __post_init__(self) -> None:
        if self.sex not in ("male", "female"):
            raise ValueError(f"sex must be 'male' or 'female', got {self.sex!r}")
        if self.weight_kg <= 0 or self.weight_kg > 300:
            raise ValueError(f"weight_kg out of range: {self.weight_kg}")
        if self.height_cm <= 0 or self.height_cm > 250:
            raise ValueError(f"height_cm out of range: {self.height_cm}")
        if self.age_years < 15 or self.age_years > 100:
            raise ValueError(f"age_years out of range: {self.age_years}")
        if self.tolerance not in TOLERANCE_VMAX_MULT:
            raise ValueError(f"tolerance must be one of {list(TOLERANCE_VMAX_MULT)}")
        if self.meal_size not in MEAL_SIZE_BUFFER:
            raise ValueError(f"meal_size must be one of {list(MEAL_SIZE_BUFFER)}")
        if self.meal_composition not in MEAL_COMPOSITION_RATE_MULT:
            raise ValueError(f"meal_composition must be one of {list(MEAL_COMPOSITION_RATE_MULT)}")
        if self.hours_since_meal < 0:
            raise ValueError("hours_since_meal cannot be negative")


# ----- Subject biology (derived) -------------------------------------------

@dataclass
class SubjectBiology:
    """
    Derived PK parameters. These feed directly into the ODE.
    Consumers should treat these as a point estimate; the optimizer draws
    Monte Carlo samples around them via `sample_subject_params`.
    """
    weight_kg: float
    widmark_r: float                 # Vd = weight_kg * widmark_r (liters)
    Vmax_g_per_hr: float             # Michaelis-Menten Vmax for hepatic elimination
    Km_g_per_L: float = 0.12         # Km (typical ~0.08-0.15 g/L)
    food_slowing_gain: float = 1.8   # alpha in ka_eff = ka / (1 + alpha * F)
    food_emptying_rate: float = 0.8  # per-hour decay of food buffer
    first_pass_fraction: float = 0.10  # fraction of absorbed dose removed pre-systemic

    @property
    def Vd_L(self) -> float:
        return self.weight_kg * self.widmark_r


# ----- Body composition -> Widmark r ---------------------------------------

def watson_tbw(sex: Sex, weight_kg: float, height_cm: float, age_years: float) -> float:
    """Watson (1980) total body water, liters."""
    if sex == "male":
        return 2.447 - 0.09516 * age_years + 0.1074 * height_cm + 0.3362 * weight_kg
    return -2.097 + 0.1069 * height_cm + 0.2466 * weight_kg


def widmark_r_from_tbw(tbw_L: float, weight_kg: float) -> float:
    """Convert TBW to the PK Widmark r. 0.806 = water fraction of whole blood."""
    return tbw_L / (weight_kg * 0.806)


# ----- Construction --------------------------------------------------------

def build_subject(profile: UserProfile) -> SubjectBiology:
    """Deterministic UserProfile -> SubjectBiology."""
    tbw = watson_tbw(profile.sex, profile.weight_kg, profile.height_cm, profile.age_years)
    r = widmark_r_from_tbw(tbw, profile.weight_kg)

    # Baseline Vmax: sex-specific, with mild allometric scaling to weight.
    base_vmax = 7.5 if profile.sex == "male" else 6.5
    base_vmax *= (profile.weight_kg / 75.0) ** 0.7
    base_vmax *= TOLERANCE_VMAX_MULT[profile.tolerance]
    # Hepatic clearance declines ~10%/decade after 40; floor at 70% of baseline.
    if profile.age_years > 40:
        base_vmax *= max(0.70, 1.0 - 0.01 * (profile.age_years - 40))

    first_pass = FIRST_PASS_BASE[profile.sex]
    if profile.meal_size == "none":
        first_pass *= 0.3  # fasted state knocks down gastric first-pass

    emptying_rate = 0.8 * MEAL_COMPOSITION_RATE_MULT[profile.meal_composition]

    return SubjectBiology(
        weight_kg=profile.weight_kg,
        widmark_r=r,
        Vmax_g_per_hr=base_vmax,
        first_pass_fraction=first_pass,
        food_emptying_rate=emptying_rate,
    )


def initial_food_buffer(profile: UserProfile, subject: SubjectBiology) -> float:
    """Remaining food buffer at T=0 given the pre-party meal and time since."""
    base = MEAL_SIZE_BUFFER[profile.meal_size]
    return float(base * np.exp(-subject.food_emptying_rate * profile.hours_since_meal))


# ----- Monte Carlo sampling ------------------------------------------------

def sample_subject_params(
    base: SubjectBiology,
    n_samples: int,
    rng: np.random.Generator,
) -> Dict[str, Any]:
    """
    Draw N parameter sets around the point estimate. Returned as a dict of
    length-N numpy arrays, for vectorized batched simulation.

    Sigma values (log-normal CV proxies):
      Vmax         ~20%  (inter-subject metabolism variability)
      Vd / r       ~ 8%  (body composition is well-constrained by Watson)
      first_pass   ~25%  (gastric ADH variability is large)
      food_rate    ~15%  (gastric emptying rate)
      food_gain    ~20%  (how strongly food slows absorption)
      Km           fixed (well-established biochemically)

    ka variability lives on the drink, not the subject — see drinks.py.
    """
    Vd_samples = base.Vd_L * rng.lognormal(mean=0.0, sigma=0.08, size=n_samples)
    Vmax_samples = base.Vmax_g_per_hr * rng.lognormal(mean=0.0, sigma=0.20, size=n_samples)
    first_pass_samples = np.clip(
        base.first_pass_fraction * rng.lognormal(mean=0.0, sigma=0.25, size=n_samples),
        0.0, 0.35,
    )
    food_rate_samples = base.food_emptying_rate * rng.lognormal(mean=0.0, sigma=0.15, size=n_samples)
    food_gain_samples = base.food_slowing_gain * rng.lognormal(mean=0.0, sigma=0.20, size=n_samples)

    return {
        "Vd":         Vd_samples,                                # (N,)
        "Vmax":       Vmax_samples,                              # (N,)
        "Km":         np.full(n_samples, base.Km_g_per_L),       # (N,)
        "first_pass": first_pass_samples,                        # (N,)
        "food_gain":  food_gain_samples,                         # (N,)
        "food_rate":  food_rate_samples,                         # (N,)
    }


def point_estimate_params(base: SubjectBiology, n_samples: int = 1) -> Dict[str, Any]:
    """N copies of the point-estimate parameters (no sampling noise)."""
    return {
        "Vd":         np.full(n_samples, base.Vd_L),
        "Vmax":       np.full(n_samples, base.Vmax_g_per_hr),
        "Km":         np.full(n_samples, base.Km_g_per_L),
        "first_pass": np.full(n_samples, base.first_pass_fraction),
        "food_gain":  np.full(n_samples, base.food_slowing_gain),
        "food_rate":  np.full(n_samples, base.food_emptying_rate),
    }
