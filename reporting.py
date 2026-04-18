"""
Post-optimization reporting: schedule text, risk summary, sensitivity
scenarios, calendar-style export.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# ---------------------------------------------------------------------------
# Clock-time helpers
# ---------------------------------------------------------------------------

def _fmt_clock(t_hr: float, start_dt: Optional[datetime]) -> str:
    if start_dt is None:
        h = int(t_hr)
        m = int(round((t_hr - h) * 60))
        if m == 60:
            h += 1
            m = 0
        return f"T+{h:02d}:{m:02d}"
    dt = start_dt + timedelta(hours=t_hr)
    return dt.strftime("%H:%M")


# ---------------------------------------------------------------------------
# Risk zones
# ---------------------------------------------------------------------------

RISK_ZONES: List[Tuple[float, float, str]] = [
    (0.000, 0.020, "Sober / negligible"),
    (0.020, 0.050, "Light — mild effects"),
    (0.050, 0.080, "Buzzed — impairment begins"),
    (0.080, 0.150, "Impaired — above US driving limit"),
    (0.150, 0.250, "Heavy impairment — coordination/judgement badly affected"),
    (0.250, 0.400, "Dangerous — blackout / alcohol poisoning risk"),
    (0.400, 1.000, "Potentially lethal"),
]


def time_in_zones(
    t: np.ndarray, bac: np.ndarray
) -> List[Tuple[str, float]]:
    """Total hours spent in each risk zone, using 1D BAC trace (usually p90)."""
    results: List[Tuple[str, float]] = []
    dt = np.diff(t)
    midpoint_bac = 0.5 * (bac[:-1] + bac[1:])
    for low, high, label in RISK_ZONES:
        in_zone = (midpoint_bac >= low) & (midpoint_bac < high)
        hours = float(dt[in_zone].sum())
        if hours > 1e-3:
            results.append((label, hours))
    return results


def time_to_threshold(
    t: np.ndarray, bac: np.ndarray, threshold: float
) -> Optional[float]:
    """
    First time after the peak at which BAC drops below threshold.
    Returns None if it never drops below in the simulated window.
    """
    if len(t) == 0:
        return None
    peak_idx = int(np.argmax(bac))
    for i in range(peak_idx, len(t)):
        if bac[i] <= threshold:
            return float(t[i])
    return None


# ---------------------------------------------------------------------------
# Schedule formatting
# ---------------------------------------------------------------------------

def format_schedule(result: Dict[str, Any]) -> str:
    start_dt = result.get("start_datetime")
    if isinstance(start_dt, str):
        start_dt = datetime.strptime(start_dt, "%H:%M")

    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("  OPTIMIZED ITINERARY")
    lines.append("=" * 72)
    profile = result["profile"]
    subject = result["subject"]
    lines.append(f"  Subject: {profile.sex}, {profile.weight_kg:.0f} kg, "
                 f"{profile.age_years:.0f} y, tolerance={profile.tolerance}")
    lines.append(f"  Meal: {profile.meal_size} ({profile.meal_composition}), "
                 f"{profile.hours_since_meal:.1f} h before start")
    lines.append(f"  Derived: Vd={subject.Vd_L:.1f} L  "
                 f"Vmax={subject.Vmax_g_per_hr:.2f} g/h  "
                 f"first-pass={subject.first_pass_fraction:.2f}")
    lines.append(f"  Target: peak BAC ≤ {result['target']:.3f}% "
                 f"(p{result['percentile']:.0f}); "
                 f"terminal BAC ≤ {result['terminal_target']:.3f}%")
    lines.append(f"  Monte Carlo: N={result['n_mc_samples']} samples")
    lines.append("-" * 72)

    if not result["actions"]:
        lines.append("  (no actions scheduled)")
    else:
        for a in result["actions"]:
            clock = _fmt_clock(a["t"], start_dt)
            phase = a["phase"]
            kind = a["kind"]
            if kind == "drink":
                lines.append(f"  [{clock}] {phase:>12}  "
                             f"🍸 {a['msg']}")
            elif kind == "snack":
                lines.append(f"  [{clock}] {phase:>12}  "
                             f"🍔 {a['msg']}")
    lines.append("=" * 72)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Risk summary
# ---------------------------------------------------------------------------

def risk_summary(result: Dict[str, Any]) -> str:
    t = result["t"]
    p10 = result["bac_p10"]
    p50 = result["bac_p50"]
    p90 = result["bac_p90"]

    peak_p50 = float(p50.max())
    peak_p90 = float(p90.max())
    peak_p10 = float(p10.max())

    target = result["target"]
    terminal_target = result["terminal_target"]

    final_p50 = float(p50[-1])
    final_p90 = float(p90[-1])

    t_p50_to_002 = time_to_threshold(t, p50, 0.02)
    t_p50_to_000 = time_to_threshold(t, p50, 0.005)
    t_p90_to_002 = time_to_threshold(t, p90, 0.02)

    start_dt = result.get("start_datetime")
    if isinstance(start_dt, str):
        start_dt = datetime.strptime(start_dt, "%H:%M")

    total_std_drinks = sum(a.get("std_drinks", 0.0)
                           for a in result["actions"]
                           if a["kind"] == "drink")
    n_drinks = sum(1 for a in result["actions"] if a["kind"] == "drink")

    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("  RISK SUMMARY")
    lines.append("=" * 72)
    lines.append(f"  Total drinks scheduled : {n_drinks}  "
                 f"({total_std_drinks:.1f} standard drinks)")
    lines.append(f"  Peak BAC (median / p90): {peak_p50:.3f}% / {peak_p90:.3f}%"
                 f"  [p10: {peak_p10:.3f}%]")
    lines.append(f"  Target peak            : {target:.3f}% "
                 f"{'✓ met' if peak_p90 <= target + 1e-6 else '✗ EXCEEDED at p90'}")
    lines.append(f"  Final BAC at sim end   : {final_p50:.3f}% / {final_p90:.3f}% "
                 f"(median / p90)")
    lines.append(f"  Terminal target        : {terminal_target:.3f}% "
                 f"{'✓ met' if final_p90 <= terminal_target + 1e-6 else '✗ EXCEEDED at p90'}")
    lines.append("")
    lines.append("  Time to BAC thresholds:")
    if t_p50_to_002 is not None:
        lines.append(f"    median → 0.02%  at {_fmt_clock(t_p50_to_002, start_dt)}")
    else:
        lines.append(f"    median → 0.02%  NOT reached in simulated window")
    if t_p50_to_000 is not None:
        lines.append(f"    median → 0.005% at {_fmt_clock(t_p50_to_000, start_dt)}")
    if t_p90_to_002 is not None:
        lines.append(f"    p90    → 0.02%  at {_fmt_clock(t_p90_to_002, start_dt)}")
    else:
        lines.append(f"    p90    → 0.02%  NOT reached in simulated window")
    lines.append("")
    lines.append("  Time in risk zones (using p90 trace — conservative):")
    zones = time_in_zones(t, p90)
    if not zones:
        lines.append("    (negligible)")
    for label, hours in zones:
        lines.append(f"    {hours:4.1f} h  —  {label}")

    if peak_p90 >= 0.25:
        lines.append("")
        lines.append("  ⚠  WARNING: p90 peak enters blackout/poisoning-risk territory.")
        lines.append("     Consider lowering target_bac or shortening the night.")
    elif peak_p90 >= 0.15:
        lines.append("")
        lines.append("  ⚠  Note: p90 peak is in the heavy-impairment zone. Coordination")
        lines.append("     and judgement will be badly affected even at the median.")

    if profile_is_high_variance(result):
        lines.append("")
        lines.append("  Note: your profile has wide uncertainty bands — the schedule")
        lines.append("  optimizes for the p90 case, so if your metabolism is closer")
        lines.append("  to average you'll stay well below the target.")

    lines.append("=" * 72)
    return "\n".join(lines)


def profile_is_high_variance(result: Dict[str, Any]) -> bool:
    p10 = result["bac_p10"]
    p90 = result["bac_p90"]
    peak_idx = int(np.argmax(result["bac_p50"]))
    spread = p90[peak_idx] - p10[peak_idx]
    return spread > 0.04   # > 0.04% spread = substantial uncertainty


# ---------------------------------------------------------------------------
# Sensitivity analysis (what-if scenarios)
# ---------------------------------------------------------------------------

def sensitivity_analysis(
    result: Dict[str, Any],
    profile,
    itinerary: List[Dict[str, Any]],
    drink_menu,
    target_bac: float,
    **kwargs,
) -> str:
    """
    Re-run the controller under a few what-if perturbations and summarize
    the effect on peak and terminal BAC.

    Each scenario is a small mutation of the inputs; we don't re-optimize
    from scratch in cases where the perturbation is about not-following-plan.
    """
    from controller import generate_schedule   # local import to avoid cycle

    base_peak = float(result["bac_p90"].max())
    base_final = float(result["bac_p90"][-1])

    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("  SENSITIVITY: what-if scenarios (p90 peak / p90 terminal)")
    lines.append("=" * 72)
    lines.append(f"  Baseline plan                       : "
                 f"{base_peak:.3f}% / {base_final:.3f}%")

    # 1. Fasted (skip the pre-party meal)
    try:
        from dataclasses import replace
        fasted_profile = replace(profile, meal_size="none", hours_since_meal=4.0)
        r = generate_schedule(fasted_profile, itinerary, drink_menu,
                              target_bac=target_bac, verbose=False, **kwargs)
        lines.append(f"  Fasted (no pre-party meal)          : "
                     f"{float(r['bac_p90'].max()):.3f}% / {float(r['bac_p90'][-1]):.3f}%")
    except Exception as e:
        lines.append(f"  Fasted scenario failed: {e}")

    # 2. Add a snack mid-session
    try:
        mid_t = sum(p["duration"] for p in itinerary) / 2.0
        snacks = [(mid_t, "small")]
        r = generate_schedule(profile, itinerary, drink_menu,
                              target_bac=target_bac, snacks=snacks,
                              verbose=False, **kwargs)
        lines.append(f"  Small snack at midpoint             : "
                     f"{float(r['bac_p90'].max()):.3f}% / {float(r['bac_p90'][-1]):.3f}%")
    except Exception as e:
        lines.append(f"  Snack scenario failed: {e}")

    # 3. Aim lower (target - 0.02)
    try:
        safer_target = max(0.03, target_bac - 0.02)
        r = generate_schedule(profile, itinerary, drink_menu,
                              target_bac=safer_target, verbose=False, **kwargs)
        total = sum(a.get("std_drinks", 0.0)
                    for a in r["actions"] if a["kind"] == "drink")
        lines.append(f"  Aim lower (target={safer_target:.3f})        : "
                     f"{float(r['bac_p90'].max()):.3f}% / {float(r['bac_p90'][-1]):.3f}% "
                     f"({total:.1f} std drinks vs baseline)")
    except Exception as e:
        lines.append(f"  Lower-target scenario failed: {e}")

    # 4. Leave the last phase 30 min early (truncate)
    try:
        if len(itinerary) >= 1 and itinerary[-1]["duration"] > 0.5:
            trimmed = [dict(p) for p in itinerary]
            trimmed[-1]["duration"] -= 0.5
            r = generate_schedule(profile, trimmed, drink_menu,
                                  target_bac=target_bac, verbose=False, **kwargs)
            lines.append(f"  Leave last phase 30 min early       : "
                         f"{float(r['bac_p90'].max()):.3f}% / {float(r['bac_p90'][-1]):.3f}%")
    except Exception as e:
        lines.append(f"  Early-leave scenario failed: {e}")

    lines.append("=" * 72)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Calendar / timer export
# ---------------------------------------------------------------------------

def export_ics(result: Dict[str, Any], path: str) -> None:
    """
    Write a minimal ICS file with a VEVENT per scheduled drink. Requires
    start_datetime to be set (datetime or HH:MM string assumed today).
    """
    start_dt = result.get("start_datetime")
    if isinstance(start_dt, str):
        start_dt = datetime.strptime(start_dt, "%H:%M")
    if start_dt is None:
        start_dt = datetime.now().replace(hour=20, minute=0, second=0, microsecond=0)

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//BAC Scheduler v3//EN"]
    for i, a in enumerate(result["actions"]):
        begin = start_dt + timedelta(hours=a["t"])
        if a["kind"] == "drink":
            dur = timedelta(minutes=a["dur_min"])
            summary = a["msg"]
        else:
            dur = timedelta(minutes=5)
            summary = a["msg"]
        end = begin + dur
        lines += [
            "BEGIN:VEVENT",
            f"UID:bac-sched-{i}@local",
            f"DTSTAMP:{datetime.now():%Y%m%dT%H%M%SZ}",
            f"DTSTART:{begin:%Y%m%dT%H%M%S}",
            f"DTEND:{end:%Y%m%dT%H%M%S}",
            f"SUMMARY:{summary}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    with open(path, "w") as f:
        f.write("\n".join(lines))
