"""
Drink taxonomy and the intake queue.

Each scheduled drink becomes one event with its own (start, end, rate, ka).
The IntakeQueue caches numpy arrays of those fields so the vectorized ODE
rhs doesn't rebuild them at every RK4 substep.

Each event ALSO gets its own stomach compartment in the ODE state vector,
which is what lets us honor per-drink ka (e.g., shots absorb faster than
beer) without approximation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Dict

import numpy as np


ETHANOL_DENSITY_G_PER_ML = 0.789
STANDARD_DRINK_G = 14.0   # US definition


@dataclass(frozen=True)
class DrinkType:
    """
    Beverage preset used by the controller and the math.

    ka_base_hr     : first-order absorption rate constant, h^-1
    carbonation    : multiplier on ka (bubbles accelerate gastric emptying)
    natural_sip_min: typical time for one serving to be consumed at a
                     relaxed pace. Shots are ~0.5 min; beers are ~15-20 min.
    """
    name: str
    abv: float
    volume_ml: float
    ka_base_hr: float
    carbonation_factor: float = 1.0
    natural_sip_min: float = 15.0

    @property
    def grams_alcohol(self) -> float:
        return self.volume_ml * self.abv * ETHANOL_DENSITY_G_PER_ML

    @property
    def ka_hr(self) -> float:
        return self.ka_base_hr * self.carbonation_factor

    @property
    def standard_drinks(self) -> float:
        return self.grams_alcohol / STANDARD_DRINK_G


# Conservative, literature-grounded presets.
# natural_sip_min is the typical time to consume ONE serving at a relaxed
# pace; values imply roughly 0.75-1 standard drink per hour, which matches
# survey data for "moderate social drinking". Shots are the exception —
# they are, by definition, consumed essentially instantly.
DRINK_PRESETS: Dict[str, DrinkType] = {
    "beer":         DrinkType("Beer",          abv=0.05, volume_ml=355,
                              ka_base_hr=2.0, carbonation_factor=1.3,
                              natural_sip_min=45.0),
    "wine":         DrinkType("Wine",          abv=0.12, volume_ml=148,
                              ka_base_hr=2.5, carbonation_factor=1.0,
                              natural_sip_min=40.0),
    "champagne":    DrinkType("Champagne",     abv=0.12, volume_ml=148,
                              ka_base_hr=2.5, carbonation_factor=1.35,
                              natural_sip_min=30.0),
    "spirit_neat":  DrinkType("Spirit (neat)", abv=0.40, volume_ml=44,
                              ka_base_hr=3.0, carbonation_factor=1.0,
                              natural_sip_min=30.0),
    "spirit_mixed": DrinkType("Spirit (mixed)", abv=0.14, volume_ml=180,
                              ka_base_hr=2.5, carbonation_factor=1.2,
                              natural_sip_min=45.0),
    "shot":         DrinkType("Shot",          abv=0.40, volume_ml=44,
                              ka_base_hr=3.5, carbonation_factor=1.0,
                              natural_sip_min=0.5),
}


# ----- Intake queue --------------------------------------------------------

class IntakeQueue:
    """
    Ordered list of drink events. Each event is a dict:
        start, end     - hours from T=0
        rate           - grams/hour delivered to its stomach compartment
        ka             - per-drink ka (before food modulation)
        grams          - total mass of this event
        drink_name     - for logging

    Snapshot/restore enables cheap speculative additions during the
    binary search (no deepcopy needed).
    """

    def __init__(self) -> None:
        self.events: List[dict] = []
        self._cache_valid: bool = False
        self._starts: Optional[np.ndarray] = None
        self._ends:   Optional[np.ndarray] = None
        self._rates:  Optional[np.ndarray] = None
        self._kas:    Optional[np.ndarray] = None

    # ----- mutation

    def add_event(
        self,
        start_t: float,
        duration_hr: float,
        grams: float,
        ka_hr: float,
        drink_name: str = "drink",
    ) -> dict:
        if duration_hr <= 0:
            duration_hr = 1e-6  # sentinel to avoid div-by-zero; ~instant bolus
        ev = {
            "start": start_t,
            "end":   start_t + duration_hr,
            "rate":  grams / duration_hr,
            "ka":    ka_hr,
            "grams": grams,
            "drink_name": drink_name,
        }
        self.events.append(ev)
        self._cache_valid = False
        return ev

    def snapshot(self) -> int:
        return len(self.events)

    def restore(self, n: int) -> None:
        if n < len(self.events):
            del self.events[n:]
            self._cache_valid = False

    # ----- access

    def __len__(self) -> int:
        return len(self.events)

    def _rebuild_cache(self) -> None:
        n = len(self.events)
        if n == 0:
            self._starts = np.zeros(0)
            self._ends   = np.zeros(0)
            self._rates  = np.zeros(0)
            self._kas    = np.zeros(0)
        else:
            self._starts = np.fromiter((e["start"] for e in self.events), float, n)
            self._ends   = np.fromiter((e["end"]   for e in self.events), float, n)
            self._rates  = np.fromiter((e["rate"]  for e in self.events), float, n)
            self._kas    = np.fromiter((e["ka"]    for e in self.events), float, n)
        self._cache_valid = True

    def arrays(self):
        """Return cached (starts, ends, rates, kas) numpy arrays."""
        if not self._cache_valid:
            self._rebuild_cache()
        return self._starts, self._ends, self._rates, self._kas
