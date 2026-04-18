# BAC Scheduler v4

A pharmacokinetic planner that optimizes a drinking schedule against a user-specified peak-BAC target, while honoring a terminal-sobriety constraint and Monte Carlo uncertainty in the underlying biology.

## What changed in v4

Compared to v3, this version adds:

- **Per-drink stomach compartments** so each drink's own absorption rate (`ka`) applies exactly to its own mass, rather than being averaged. Makes mixing beer with shots mathematically honest.
- **Monte Carlo ensemble** (N=100) around the user's point estimate, with a configurable percentile constraint (default p90). The schedule is safe for ~90% of people matching the input profile on paper, not just the median case.
- **Terminal-sobriety constraint**: BAC must be ≤ `terminal_target` (default 0.02%) by the end of the simulation window. Prevents the v3 behavior of holding you at target right up until the last minute.
- **Body-composition personalization** via Watson total-body-water formula, giving a Widmark `r` that reflects sex, weight, height, and age.
- **Gastric first-pass metabolism** (sex-dependent, reduced when fasted), **tolerance/chronic-use multiplier** on Vmax, and **age-related decline** in hepatic clearance.
- **Richer food model**: meal size (none → large), meal composition (carb/balanced/fat-heavy, changing gastric emptying rate), time since last meal. Mid-session snacks are a real action type that bumps the food buffer.
- **Non-concurrent drinking**: one drink at a time per decision, spaced by each drink's natural sip time (shots are effectively instant, beers ~45 min).
- **Risk summary** with peak CI, time-to-sober, time spent in each risk zone.
- **Sensitivity panel**: what happens under fasted / snack / lower-target / leave-early perturbations.
- **Clock times** in all outputs when `start_datetime` is set.
- **Calendar export** (`.ics`) for timed reminders.

## Quick start

```python
from datetime import datetime
from bac_scheduler import (
    UserProfile, DRINK_PRESETS,
    generate_schedule, format_schedule, risk_summary, plot_night,
)

profile = UserProfile(
    sex="male", weight_kg=75, height_cm=178, age_years=30,
    tolerance="moderate",
    meal_size="medium", meal_composition="balanced", hours_since_meal=2.0,
)

itinerary = [
    {"name": "Pregame",   "duration": 1.5, "mode": "continuous"},
    {"name": "Uber",      "duration": 0.5, "mode": "zero"},
    {"name": "Nightclub", "duration": 3.0, "mode": "discrete", "style": "sprinter"},
]

result = generate_schedule(
    profile=profile,
    itinerary=itinerary,
    drink_menu=list(DRINK_PRESETS.values()),
    target_bac=0.08,
    terminal_target=0.02,
    terminal_window_hr=2.0,
    n_mc_samples=100,
    percentile=90,
    start_datetime=datetime(2026, 4, 17, 20, 0),
)

print(format_schedule(result))
print(risk_summary(result))
plot_night(result, save_path="schedule.png")
```

Run the included demo:

```
python -m bac_scheduler.demo
```

## Phase modes

- **`continuous`** — sipping mode. The controller decides how much to pour and over how long, at each 15-min decision point. Used for pregame lounge drinking.
- **`discrete`** — one-drink-per-order mode. The controller picks a drink type from the menu and a pacing style (`"sprinter"` or `"marathoner"`). Used for club/bar settings.
- **`zero`** — dry phase. No decisions are made; dynamics advance. Used for Uber rides, dinner interludes, etc.

## Drink menu

All six presets are available in all modes: `beer`, `wine`, `champagne`, `spirit_neat`, `spirit_mixed`, `shot`. You can pass a subset by filtering `DRINK_PRESETS` or construct custom `DrinkType` instances.

## How the controller works

Every 15 minutes (configurable via `dt_control_min`):

1. If a drink is still being consumed, skip this decision (no double-fisting).
2. Otherwise, for each drink type in the menu, binary-search for the largest feasible pour such that:
   - `p90(peak BAC over the full horizon + terminal window) ≤ target × 0.95`
   - `p90(BAC at terminal time) ≤ terminal_target × 0.95`
3. Pick the highest-alcohol feasible option.
4. In `discrete` mode, picking "largest feasible" happens at the user's preferred pacing style first; if nothing fits at that pace, the binary search falls back to slower pacing of the best candidate.
5. Advance the state using the full Monte Carlo ensemble; repeat.

The 5% internal safety margin absorbs finite-sample variance in the p90 estimate (N=100) and small integrator drift.

## Important limitations

**This is a model, not a measurement.** BAC from a breathalyzer is the ground truth; this predictor is an educated guess. It cannot account for illness, medications, hormonal cycle effects, unusual metabolism, or the specific pour size your bartender happens to give you. Use the output as a planning aid, not a license.

**Behavioral tolerance ≠ metabolic tolerance.** A chronic drinker metabolizes faster (MEOS induction raises Vmax), so the model produces lower BAC curves for them. This does *not* mean impairment is proportionally lower — behavioral tolerance is real but shallow, and judgment/coordination at a given BAC is much less protected than the subjective sense of "handling it well" suggests.

**The p90 constraint is about parameter uncertainty, not situational variability.** It says the schedule is safe across plausible versions of *your* biology. It cannot protect against you being offered a generous pour, an unexpected round of shots, or a skipped meal that day.

**Driving.** Do not drive at any BAC. The 0.08% reference line is a legal threshold, not a safety threshold.

## Package layout

```
bac_scheduler/
    biology.py     UserProfile, SubjectBiology, Watson TBW, Monte Carlo sampling
    drinks.py      DrinkType, presets, IntakeQueue
    dynamics.py    Vectorized batched ODE
    controller.py  Schedule generation, feasibility checks, drink selection
    reporting.py   Text summaries, risk zones, sensitivity, ICS export
    plotting.py    Matplotlib output with uncertainty bands
    demo.py        Runnable example
```
