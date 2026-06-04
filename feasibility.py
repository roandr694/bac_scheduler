"""
Feasibility analysis.

Given a user's biology and their constraints, what target BAC shapes are
actually achievable? This module computes closed-form answers that help
the user understand the trade-offs BEFORE running the expensive optimizer.

Key quantities:
  max_sustainable_plateau   : highest plateau BAC that decays to terminal
                              target within terminal_window
  max_safe_peak             : peak BAC that decays to terminal target in
                              terminal_window (one-shot peak, not plateau)
  time_to_threshold         : hours from a given BAC to decay to threshold
  total_max_drinks          : upper bound on drinks feasible given peak + term
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

from biology import SubjectBiology


# ---------------------------------------------------------------------------
# Elimination kinetics — closed form
# ---------------------------------------------------------------------------

def elimination_rate_bac_per_hr(
    subject: SubjectBiology,
    bac_percent: float,
) -> float:
    """
    How fast does BAC drop at a given BAC level, in %/hr?

    BAC (%) -> blood ethanol conc (g/L):  C = BAC * 10
    Elimination (g/hr): Vmax * C / (Km + C)
    Rate of BAC drop (%/hr): elim_rate / Vd / 10
    """
    C = bac_percent * 10.0   # g/L
    elim_g_hr = subject.Vmax_g_per_hr * C / (subject.Km_g_per_L + C)
    return elim_g_hr / subject.Vd_L / 10.0


def time_to_threshold(
    subject: SubjectBiology,
    bac_start: float,
    bac_target: float,
    dt: float = 1.0 / 60.0,
) -> float:
    """
    How long does it take BAC to decay from bac_start to bac_target?
    Uses Michaelis-Menten explicitly (no linearization).
    Returns hours. Returns inf if bac_start <= bac_target.
    """
    if bac_start <= bac_target + 1e-9:
        return 0.0
    bac = bac_start
    t = 0.0
    max_iters = int(48.0 / dt)  # cap at 48 hours
    for _ in range(max_iters):
        rate = elimination_rate_bac_per_hr(subject, bac)
        bac -= rate * dt
        t += dt
        if bac <= bac_target:
            return t
    return float("inf")


def max_sustainable_plateau(
    subject: SubjectBiology,
    terminal_target: float,
    terminal_window_hr: float,
) -> float:
    """
    Highest plateau BAC B such that decay from B to terminal_target
    fits in terminal_window_hr.

    Binary-searched because decay is nonlinear (MM kinetics).
    """
    lo, hi = terminal_target, 0.50
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        decay_time = time_to_threshold(subject, mid, terminal_target)
        if decay_time <= terminal_window_hr:
            lo = mid
        else:
            hi = mid
    return lo


def max_safe_peak(
    subject: SubjectBiology,
    terminal_target: float,
    terminal_window_hr: float,
    total_duration_hr: float,
    peak_time_fraction: float = 0.4,
) -> float:
    """
    Highest peak BAC achievable at some point mid-night, given the terminal
    constraint. Assumes the peak happens at `peak_time_fraction` of the way
    through the total night duration (so there's remaining active time plus
    the terminal window available for decay).

    This is MORE GENEROUS than max_sustainable_plateau — a peak you pass
    through is easier than a plateau you hold.
    """
    # Available decay window: from peak time to end of night + terminal window
    remaining_active = total_duration_hr * (1.0 - peak_time_fraction)
    decay_window = remaining_active + terminal_window_hr
    return max_sustainable_plateau(subject, terminal_target, decay_window)


# ---------------------------------------------------------------------------
# Estimated alcohol budget
# ---------------------------------------------------------------------------

def estimate_max_grams(
    subject: SubjectBiology,
    total_duration_hr: float,
    target_bac: float,
) -> float:
    """
    Rough upper bound on total alcohol grams you can consume across the
    night while staying near target BAC.

    Steady-state (full absorption): at plateau BAC B, input rate must match
    elimination rate. So max_rate = elimination_rate(B) grams/hr.
    Over total_duration: max_rate * duration grams.

    This ignores first-pass and absorption delays, so actual capacity is
    a bit lower. Use as a sanity check for "is this plan insane?"
    """
    # At target BAC, what elimination rate are we running at?
    C = target_bac * 10.0  # g/L
    elim_g_per_hr = subject.Vmax_g_per_hr * C / (subject.Km_g_per_L + C)
    # Account for first-pass (only 1-first_pass of ingested actually counts)
    input_needed = elim_g_per_hr / max(1.0 - subject.first_pass_fraction, 0.1)
    return input_needed * total_duration_hr


# ---------------------------------------------------------------------------
# Top-level feasibility report
# ---------------------------------------------------------------------------

@dataclass
class FeasibilityReport:
    """Diagnostic for what's achievable given constraints."""
    target_bac: float
    terminal_target: float
    terminal_window_hr: float
    max_plateau: float                    # highest sustainable plateau BAC
    max_peak: float                       # highest safe one-shot peak
    time_from_target_to_terminal: float   # hrs to decay target -> terminal
    is_plateau_feasible: bool             # can we sit at target_bac?
    is_peak_feasible: bool                # can we even touch target_bac?
    estimated_max_std_drinks: float       # approximate drink budget
    warnings: List[str]
    info: List[str]

    def describe(self) -> str:
        lines = []
        lines.append("=" * 76)
        lines.append("  FEASIBILITY REPORT")
        lines.append("=" * 76)
        lines.append(f"  Requested target BAC: {self.target_bac:.3f}%")
        lines.append(f"  Terminal target:      {self.terminal_target:.3f}% "
                     f"within {self.terminal_window_hr:.1f}h")
        lines.append("-" * 76)
        lines.append(f"  Max sustainable plateau: {self.max_plateau:.3f}%")
        lines.append(f"  Max one-shot peak:       {self.max_peak:.3f}%")
        lines.append(f"  Decay time target→term:  "
                     f"{self.time_from_target_to_terminal:.2f}h")
        lines.append(f"  Drinks budget (approx):  "
                     f"{self.estimated_max_std_drinks:.1f} standard drinks")
        lines.append("-" * 76)
        if self.warnings:
            lines.append("  ⚠  WARNINGS:")
            for w in self.warnings:
                lines.append(f"     • {w}")
        if self.info:
            lines.append("  ℹ  Notes:")
            for i in self.info:
                lines.append(f"     • {i}")
        if not self.warnings and not self.info:
            lines.append("  ✓ All requests are physically feasible.")
        lines.append("=" * 76)
        return "\n".join(lines)


def analyze_feasibility(
    subject: SubjectBiology,
    target_bac: float,
    itinerary: List[Dict[str, Any]],
    terminal_target: float = 0.02,
    terminal_window_hr: float = 2.0,
    safety_ceiling: float = 0.15,
) -> FeasibilityReport:
    """Compute what's achievable BEFORE running the optimizer."""
    warnings_: List[str] = []
    info: List[str] = []

    max_plateau = max_sustainable_plateau(
        subject, terminal_target, terminal_window_hr
    )
    total_dur = sum(p["duration"] for p in itinerary
                    if p.get("mode", "zero") != "zero")
    max_peak = max_safe_peak(
        subject, terminal_target, terminal_window_hr,
        total_duration_hr=total_dur,
    )
    decay_time = time_to_threshold(subject, target_bac, terminal_target)

    est_budget = estimate_max_grams(subject, total_dur, target_bac) / 14.0

    is_plateau = target_bac <= max_plateau + 1e-6
    is_peak = target_bac <= max_peak + 1e-6

    if target_bac > safety_ceiling:
        warnings_.append(
            f"Target BAC {target_bac:.3f}% exceeds safety ceiling "
            f"{safety_ceiling:.3f}% — optimizer will clamp to ceiling."
        )

    if not is_peak:
        warnings_.append(
            f"Target BAC {target_bac:.3f}% is above the highest peak that "
            f"can still decay to {terminal_target:.3f}% by the end of the "
            f"simulation: max_peak = {max_peak:.3f}%. "
            f"Consider lowering target_bac, raising terminal_target, or "
            f"raising terminal_window_hr."
        )
    elif not is_plateau:
        info.append(
            f"Target BAC {target_bac:.3f}% is reachable as a peak but not "
            f"as a plateau. Max sustainable plateau is {max_plateau:.3f}%. "
            f"The 'steady' preset will be forced to undershoot; "
            f"'minimum_drinks' or 'gentle_arc' can hit target_bac as a peak."
        )

    if decay_time > terminal_window_hr:
        info.append(
            f"Natural decay from {target_bac:.3f}% to {terminal_target:.3f}% "
            f"takes {decay_time:.2f}h — longer than the {terminal_window_hr:.1f}h "
            f"terminal window. The optimizer will have to leave target below "
            f"nominal to meet terminal."
        )

    return FeasibilityReport(
        target_bac=target_bac,
        terminal_target=terminal_target,
        terminal_window_hr=terminal_window_hr,
        max_plateau=max_plateau,
        max_peak=max_peak,
        time_from_target_to_terminal=decay_time,
        is_plateau_feasible=is_plateau,
        is_peak_feasible=is_peak,
        estimated_max_std_drinks=est_budget,
        warnings=warnings_,
        info=info,
    )
