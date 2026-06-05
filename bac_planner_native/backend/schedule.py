"""
Drinking schedule representation.

A Schedule is a list of DrinkEvent records. This is what the optimizer
searches over and what the simulator evaluates.

Key design choice: the encoding for CMA-ES is a flat real-valued vector.
We decode it into a Schedule by:
  - reading one slot per decision point
  - each slot contributes a (probability, drink_type_logits, grams, duration)
  - slots with probability below a threshold contribute no drink
  - for discrete-mode phases, grams is forced to one full serving and
    the drink is chosen from the phase's menu only
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from drinks import DrinkType


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DrinkEvent:
    """One drink in a schedule."""
    t_start: float              # hours from T=0
    duration_hr: float          # how long to drink it
    drink: DrinkType            # which beverage
    grams: float                # alcohol grams (continuous mode)
                                # = drink.grams_alcohol for discrete mode

    @property
    def t_end(self) -> float:
        return self.t_start + self.duration_hr

    def describe(self) -> str:
        servings = self.grams / self.drink.grams_alcohol
        std = self.grams / 14.0
        dur_min = self.duration_hr * 60.0
        if dur_min < 1.0:
            dur_str = "instant"
        else:
            dur_str = f"{dur_min:.0f} min"
        return (f"{servings:.2f}× {self.drink.name} "
                f"({std:.1f} std) over {dur_str}")


@dataclass
class Schedule:
    """Ordered list of drink events. No overlap guaranteed by construction."""
    events: List[DrinkEvent] = field(default_factory=list)

    def add(self, ev: DrinkEvent) -> None:
        self.events.append(ev)

    def sort(self) -> None:
        self.events.sort(key=lambda e: e.t_start)

    def __len__(self) -> int:
        return len(self.events)

    def total_grams(self) -> float:
        return sum(e.grams for e in self.events)

    def total_std_drinks(self) -> float:
        return self.total_grams() / 14.0


# ---------------------------------------------------------------------------
# Slot structure — the optimizer sees one "slot" per decision point
# ---------------------------------------------------------------------------

@dataclass
class SlotSpec:
    """Describes a single decision slot the optimizer can fill."""
    t_start: float              # when this slot begins
    t_end: float                # when this slot ends (start of next slot)
    phase_idx: int              # which phase this slot belongs to
    phase_name: str
    mode: str                   # 'continuous' | 'discrete' | 'zero'
    menu: List[DrinkType]       # drinks available here
    style: Optional[str] = None # 'sprinter' | 'marathoner' | None


def build_slot_specs(
    itinerary: List[Dict[str, Any]],
    drink_menu: List[DrinkType],
    dt_slot_min: float = 15.0,
) -> List[SlotSpec]:
    """Discretize the night into decision slots."""
    slots: List[SlotSpec] = []
    dt = dt_slot_min / 60.0
    t = 0.0
    for phase_idx, phase in enumerate(itinerary):
        phase_dur = float(phase["duration"])
        mode = phase.get("mode", "zero")
        style = phase.get("style")
        phase_menu = phase.get("menu", drink_menu)

        n_slots = max(1, int(round(phase_dur / dt)))
        slot_dur = phase_dur / n_slots
        for k in range(n_slots):
            slots.append(SlotSpec(
                t_start=t + k * slot_dur,
                t_end=t + (k + 1) * slot_dur,
                phase_idx=phase_idx,
                phase_name=phase["name"],
                mode=mode,
                menu=phase_menu,
                style=style,
            ))
        t += phase_dur
    return slots


# ---------------------------------------------------------------------------
# Encoding: real vector -> Schedule
# ---------------------------------------------------------------------------
#
# For each slot we allocate VARS_PER_SLOT variables in the search vector:
#     [0]           fire_logit:     sigmoid -> P(drink in this slot)
#     [1..K]        drink_logits:   softmax -> distribution over menu
#     [K+1]         grams_norm:     [0,1] mapped to [min_g, max_g] (continuous)
#                                   ignored for discrete mode
#     [K+2]         duration_norm:  [0,1] mapped to a bucketed duration
# where K = max menu size across all slots (padded).
# ---------------------------------------------------------------------------

DURATION_BUCKETS_HR = [
    1.0 / 120.0,   # 30 sec — shot/chug
    3.0 / 60.0,    # 3 min — fast chug
    10.0 / 60.0,   # 10 min — brisk
    25.0 / 60.0,   # 25 min — normal sip
    50.0 / 60.0,   # 50 min — slow nurse
]

FIRE_THRESHOLD = 0.5  # logit->P above this means "drink in this slot"


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + np.exp(-x))


def _softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


def vars_per_slot(menu_size: int) -> int:
    """Variables per slot: fire + K drink logits + grams_norm + duration_norm."""
    return 1 + menu_size + 1 + 1


def encode_bounds(slots: List[SlotSpec]) -> tuple:
    """
    Return (lower, upper) arrays bounding the CMA-ES search.

    Fire logits: [-6, 6] (covers P from ~0.002 to ~0.998)
    Drink logits: [-3, 3]
    Grams norm: [0, 1]
    Duration norm: [0, 1]
    """
    # All slots have the same K (padded to max menu across phases)
    K = max(len(s.menu) for s in slots) if slots else 1
    vps = vars_per_slot(K)
    lower = []
    upper = []
    for _ in slots:
        lower += [-6.0]            # fire
        lower += [-3.0] * K        # drink logits
        lower += [0.0, 0.0]        # grams_norm, duration_norm
        upper += [6.0]
        upper += [3.0] * K
        upper += [1.0, 1.0]
    return np.array(lower), np.array(upper), K, vps


def decode_schedule(
    x: np.ndarray,
    slots: List[SlotSpec],
    K: int,
    vps: int,
    min_grams_frac: float = 0.3,
    max_grams_frac: float = 2.0,
) -> Schedule:
    """
    Decode a flat search vector into a Schedule.

    min/max_grams_frac apply to continuous mode and are multipliers on
    the chosen drink's nominal serving grams.
    """
    sched = Schedule()
    last_end = -np.inf    # enforce no-overlap

    for i, slot in enumerate(slots):
        if slot.mode == "zero":
            continue

        base = i * vps
        fire_logit = x[base]
        drink_logits = x[base + 1: base + 1 + K]
        grams_norm = x[base + 1 + K]
        dur_norm = x[base + 2 + K]

        # Only consider drinks that actually exist in this slot's menu
        n_menu = len(slot.menu)
        valid_logits = drink_logits[:n_menu]

        fire_prob = _sigmoid(fire_logit)
        if fire_prob < FIRE_THRESHOLD:
            continue

        # Pick drink
        probs = _softmax(valid_logits)
        drink_idx = int(np.argmax(probs))
        drink = slot.menu[drink_idx]

        # Pick duration
        bucket_idx = int(np.clip(dur_norm * len(DURATION_BUCKETS_HR),
                                 0, len(DURATION_BUCKETS_HR) - 1))
        duration_hr = DURATION_BUCKETS_HR[bucket_idx]

        # Pick grams
        if slot.mode == "discrete":
            grams = drink.grams_alcohol  # one full serving, always
            # Discrete-mode duration scales with drink's natural sip time
            # and the phase style
            style_mult = 0.33 if slot.style == "sprinter" else 1.0
            duration_hr = max(drink.natural_sip_min / 60.0 * style_mult,
                              1.0 / 120.0)
        else:  # continuous
            g_min = min_grams_frac * drink.grams_alcohol
            g_max = max_grams_frac * drink.grams_alcohol
            grams = g_min + grams_norm * (g_max - g_min)

        # Enforce no-overlap: skip if last drink hasn't finished
        if slot.t_start < last_end - 1e-9:
            continue

        # Skip if this drink would extend beyond the phase end
        if slot.t_start + duration_hr > slot.t_end + 1e-9:
            # For discrete mode, this is common — allow it to spill a bit
            # but cap at phase boundary to avoid weirdness
            if slot.mode == "continuous":
                duration_hr = slot.t_end - slot.t_start
                if duration_hr < 1.0 / 3600.0:
                    continue

        ev = DrinkEvent(
            t_start=slot.t_start,
            duration_hr=duration_hr,
            drink=drink,
            grams=grams,
        )
        sched.add(ev)
        last_end = ev.t_end

    sched.sort()
    return sched
