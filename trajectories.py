"""
Target BAC trajectory.

A "trajectory" is the BAC curve the user wants over the night, plus a
per-moment weight telling the optimizer how much it cares about matching
that value. The user defines this curve directly by placing/adjusting
anchors (in the web editor); we interpolate between them.

There are no canned "night shapes" — the adjustable curve IS the intent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np


@dataclass
class TargetTrajectory:
    """A sampled target BAC curve + per-moment weights."""
    t: np.ndarray          # time axis, hours
    bac: np.ndarray        # desired BAC at each time
    weight: np.ndarray     # how much the optimizer cares at each time
    name: str = "custom"
    description: str = "custom adjustable curve"

    def sample(self, t_query: np.ndarray) -> tuple:
        """Interpolate curve + weights onto a query time axis."""
        bac_q = np.interp(t_query, self.t, self.bac)
        w_q = np.interp(t_query, self.t, self.weight)
        return bac_q, w_q


def target_from_anchors(
    anchors: Sequence[Dict[str, float]],
    *,
    bac_cap: Optional[float] = None,
    dt: float = 1.0 / 60.0,
    name: str = "custom",
    description: Optional[str] = None,
) -> TargetTrajectory:
    """
    Build a TargetTrajectory by linear interpolation between (t, bac) anchors.

    Each anchor is a dict with at least 't' and 'bac'; an optional 'weight'
    defaults to 1.0. Anchors are sorted by time. If `bac_cap` is given, anchor
    BAC values are clamped to it (used to keep the user under the safety wall).
    """
    if not anchors:
        raise ValueError("target_from_anchors needs at least one anchor")

    ordered = sorted(anchors, key=lambda a: a["t"])
    t_anchors = np.array([a["t"] for a in ordered], dtype=float)
    bac_anchors = np.array([a["bac"] for a in ordered], dtype=float)
    if bac_cap is not None:
        bac_anchors = np.minimum(bac_anchors, bac_cap)
    w_anchors = np.array([a.get("weight", 1.0) for a in ordered], dtype=float)

    t_grid = np.arange(t_anchors[0], t_anchors[-1] + dt, dt)
    bac_grid = np.interp(t_grid, t_anchors, bac_anchors)
    w_grid = np.interp(t_grid, t_anchors, w_anchors)

    if description is None:
        description = f"custom curve with {len(ordered)} anchors"
    return TargetTrajectory(t_grid, bac_grid, w_grid, name, description)
