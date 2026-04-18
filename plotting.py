"""
Plotting: BAC trajectory with Monte Carlo uncertainty bands, phase shading,
drink markers, and risk-zone reference lines.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import numpy as np
import matplotlib.pyplot as plt
import matplotlib.dates as mdates


RISK_REF_LINES = [
    (0.02, "#1f7a3f", "0.02% — negligible"),
    (0.05, "#7aa93f", "0.05% — light"),
    (0.08, "#d89800", "0.08% — US driving limit"),
    (0.15, "#c44a2a", "0.15% — heavy impairment"),
    (0.25, "#7a1a1a", "0.25% — blackout risk"),
]

PHASE_COLORS = {
    "continuous": "#e8f0ff",
    "discrete":   "#ffeedc",
    "zero":       "#eaeaea",
}


def plot_night(
    result: Dict[str, Any],
    save_path: Optional[str] = None,
    show: bool = False,
    figsize=(14, 7),
) -> plt.Figure:
    """BAC over time with uncertainty bands, phase shading, drink markers."""
    t = result["t"]
    p10 = result["bac_p10"]
    p50 = result["bac_p50"]
    p90 = result["bac_p90"]
    target = result["target"]
    terminal_target = result["terminal_target"]
    percentile = result["percentile"]

    y_max_raw = max(float(p90.max()) * 1.25, target * 1.4, 0.06)
    y_max = float(np.ceil(y_max_raw * 50.0) / 50.0)

    start_dt = result.get("start_datetime")
    if isinstance(start_dt, str):
        start_dt = datetime.strptime(start_dt, "%H:%M")
    use_clock = start_dt is not None

    def to_x(t_hr):
        if use_clock:
            if np.isscalar(t_hr):
                return start_dt + timedelta(hours=float(t_hr))
            return [start_dt + timedelta(hours=float(x)) for x in np.asarray(t_hr)]
        return t_hr

    fig, ax = plt.subplots(figsize=figsize)
    ax.set_ylim(0, y_max)

    # Phase backgrounds + labels
    phase_start = 0.0
    for phase in result["itinerary"]:
        dur = phase["duration"]
        mode = phase.get("mode", "zero")
        color = PHASE_COLORS.get(mode, "#f5f5f5")
        x0 = to_x(phase_start)
        x1 = to_x(phase_start + dur)
        ax.axvspan(x0, x1, color=color, alpha=0.55, zorder=0)
        mid_x = to_x(phase_start + dur / 2.0)
        ax.text(mid_x, y_max * 0.965, phase["name"],
                ha="center", va="top", fontsize=10, alpha=0.75,
                fontweight="bold")
        ax.text(mid_x, y_max * 0.915, f"({mode})",
                ha="center", va="top", fontsize=8, alpha=0.55)
        phase_start += dur

    # Risk-zone reference lines (only those within the y-range)
    t_right = float(t[-1])
    x_right = to_x(t_right)
    for y, color, label in RISK_REF_LINES:
        if y > y_max * 0.99:
            continue
        ax.axhline(y, color=color, linestyle=":", linewidth=0.7, alpha=0.6, zorder=1)
        ax.text(x_right, y, f"  {label}",
                va="center", ha="left", fontsize=7, color=color, alpha=0.9)

    # Uncertainty band + traces
    x = to_x(t) if use_clock else t
    ax.fill_between(x, p10, p90, color="#4a6fa5", alpha=0.25,
                    label=f"p10 – p{percentile:.0f} band", zorder=2)
    ax.plot(x, p50, color="#1f3a78", linewidth=2.2,
            label="Median BAC", zorder=4)
    ax.plot(x, p90, color="#7a1a1a", linewidth=1.3, linestyle="--",
            alpha=0.9, label=f"p{percentile:.0f} BAC", zorder=3)

    # Targets
    ax.axhline(target, color="#c44a2a", linewidth=1.5, linestyle="-",
               alpha=0.85, label=f"Target ({target:.3f}%)", zorder=3)
    ax.axhline(terminal_target, color="#1f7a3f", linewidth=1.0, linestyle="-",
               alpha=0.6, label=f"Terminal ({terminal_target:.3f}%)", zorder=3)

    # Drink & snack markers
    for a in result["actions"]:
        x0 = to_x(a["t"])
        if a["kind"] == "drink":
            ax.axvline(x0, color="#1f3a78", linestyle="-", linewidth=0.6,
                       alpha=0.35, zorder=2)
            ax.text(x0, y_max * 0.68, f"  {a['drink']}", rotation=90,
                    ha="left", va="top", fontsize=7, alpha=0.75)
        elif a["kind"] == "snack":
            ax.axvline(x0, color="#7a5a2a", linestyle=":", linewidth=0.8,
                       alpha=0.6, zorder=2)
            ax.text(x0, y_max * 0.68, "  snack", rotation=90,
                    ha="left", va="top", fontsize=7, alpha=0.6,
                    color="#7a5a2a")

    # Axes & cosmetics
    ax.set_ylabel("BAC (%)", fontsize=11)
    if use_clock:
        ax.set_xlabel("Clock time", fontsize=11)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    else:
        ax.set_xlabel("Hours from start", fontsize=11)

    profile = result["profile"]
    subject = result["subject"]
    title = (f"BAC Schedule — {profile.sex} {profile.weight_kg:.0f}kg "
             f"{profile.age_years:.0f}y, {profile.tolerance}  |  "
             f"target p{percentile:.0f} ≤ {target:.3f}%  "
             f"(Vd={subject.Vd_L:.1f}L, Vmax={subject.Vmax_g_per_hr:.2f}g/h)")
    ax.set_title(title, fontsize=11)
    ax.grid(True, axis="y", alpha=0.25, zorder=0)
    ax.legend(loc="upper left", fontsize=9, framealpha=0.9)

    fig.tight_layout()
    if save_path:
        fig.savefig(save_path, dpi=140, bbox_inches="tight")
    if show:
        plt.show()
    return fig
