# BAC Scheduler

A global optimizer that finds the best drinking schedule to match a BAC
trajectory **you draw yourself**, subject to Monte Carlo safety constraints —
with closed-form feasibility analysis that tells you up front what's actually
achievable given your biology.

## The idea

The system separates *what you want* from *how to achieve it*.

- **Intent — you draw it.** You sculpt the BAC *curve* you want over the
  night by dragging anchors in the web editor. There are no canned "night
  shapes" to pick from; the curve you draw is the intent.
- **Control.** CMA-ES searches over drink schedules (type / grams / duration
  / when) to minimize tracking error against your curve, subject to Monte
  Carlo p90 safety constraints.
- **Feasibility.** Before optimizing, closed-form analysis computes what's
  physically achievable (max plateau, max one-shot peak, decay time, drinks
  budget) given your biology and constraints. The editor seeds your starting
  curve inside that envelope and shows the numbers.

## The interface: the local planner app

The primary way to use this is the browser-based planner under `stage4/`.

```
pip install -r requirements.txt
python stage4/app.py
```

Then open **http://localhost:5000**. The app is local-only and stores accounts,
profiles, custom drinks, and saved plans in `bac_scheduler.sqlite3`.

The left setup panel lets you configure:

- Local username/password session for saving plans on this machine
- Biology and meal profile fields
- Night phases, durations, drinking mode, style, and phase-specific drink menu
- Built-in drink presets plus custom drinks
- Safety ceiling and visible terminal-goal presets
- Save/load/new-plan actions

The right workspace keeps the target curve as the main intent surface. You
drag anchors to sculpt BAC over time, review terminal-goal guidance, optionally
apply a suggested taper, regenerate anchors after setup changes, and run the
optimizer. The result plot overlays the exact target submitted to the optimizer
against the simulated BAC median and p10-p90 band.

See [stage4/README.md](stage4/README.md) for details.

## Native iPhone app

The separate native project lives in `bac_planner_native/` and is named
**NightCurve**. It keeps the original web project intact, removes login and
network dependencies, and runs calculations fully on the iPhone.

The native app uses the same pharmacokinetic model and objective, but it does
not run the Python CMA-ES optimizer. It uses an on-device Swift optimizer with
bounded diagonal evolution search, local schedule refinements, and a separate
verification ensemble. Results should be behaviorally close to the Python
backend, but not identical.

See [bac_planner_native/README.md](bac_planner_native/README.md) for app setup
and [docs/math_algorithms_and_decision_model.md](docs/math_algorithms_and_decision_model.md)
for the math-level comparison and limitations.

## Using the engine directly

```python
import numpy as np
from biology import UserProfile
from drinks import DRINK_PRESETS
from trajectories import target_from_anchors
from optimizer import optimize_schedule

profile = UserProfile(
    sex="male", weight_kg=75, height_cm=178, age_years=30,
    tolerance="moderate", meal_size="medium",
    meal_composition="balanced", hours_since_meal=2.0,
)

itinerary = [
    {"name": "Pregame",   "duration": 1.5, "mode": "continuous"},
    {"name": "Uber",      "duration": 0.5, "mode": "zero"},
    {"name": "Nightclub", "duration": 3.0, "mode": "discrete", "style": "sprinter"},
]

# The BAC curve you want, as (t, bac) anchors — same thing the editor builds.
target = target_from_anchors([
    {"t": 0.0, "bac": 0.00},
    {"t": 1.5, "bac": 0.05},
    {"t": 3.5, "bac": 0.05},
    {"t": 5.0, "bac": 0.035},
    {"t": 7.0, "bac": 0.02},
])

result = optimize_schedule(
    profile=profile,
    itinerary=itinerary,
    drink_menu=list(DRINK_PRESETS.values()),
    target=target,
    safety_ceiling=0.15,    # hard wall, cannot exceed
    terminal_target=0.02,   # BAC by end of the terminal window
    terminal_window_hr=2.0,
)
print(result["diagnostics"])
```

## Key concepts

### Target curve vs actual BAC

The plot shows the **target curve** (your intent) and the **actual simulated
BAC** (median with a p10–p90 uncertainty band). The gap between them is the
"tracking error" the optimizer minimizes.

### Safety ceiling vs terminal goals

- `safety_ceiling` (default 0.15%) — a hard upper wall. The optimizer
  heavily penalizes any schedule whose p90 BAC exceeds this. The editor will
  not let you draw above it.
- Terminal goals in the web editor are visible presets:
  - **Curve Only** — match the drawn curve; no final BAC target is enforced.
  - **Lower After Night** — show an advisory taper toward 0.05%.
  - **Very Low Later** — show an advisory taper toward 0.02%.

Advisory terminal goals become enforced only if the submitted curve already
includes that taper, for example after clicking **Use suggested curve**.

### The feasibility frontier

`feasibility.analyze_feasibility` computes, in closed form:

- **Max sustainable plateau** — the highest BAC you can *hold* through your
  active phases and still decay to `terminal_target` in `terminal_window_hr`.
- **Max one-shot peak** — the highest BAC you can *touch* mid-night and still
  decay in time. Usually higher than the max plateau.
- **Drinks budget (approx)** — an upper bound on standard drinks consistent
  with staying near your target BAC.

### Discrete vs continuous mode

Per phase:

- `continuous` — optimizer picks drink type, grams (0.3×–2× a standard
  serving), and a bucketed duration. Models lounge/pregame drinking.
- `discrete` — optimizer picks drink type only; grams = one full serving,
  duration = the drink's natural sip time × style multiplier. Models bar/club
  drinking.
- `zero` — no drinks. Models Uber rides, dinner, etc.

## Files

```
bac_scheduler/
  __init__.py        Package API
  biology.py         UserProfile + Monte Carlo sampling
  drinks.py          DrinkType + presets + IntakeQueue
  dynamics.py        Shared batched ODE and RK4 integration
  simulator.py       Schedule-to-dynamics adapter
  schedule.py        Schedule repr + CMA-ES encoding
  trajectories.py    TargetTrajectory + anchor-based curve builder
  feasibility.py     Closed-form achievability diagnostics
  optimizer.py       CMA-ES schedule search
  stage4/            Flask web editor — the interface
```

## Honest limitations

- **CMA-ES is stochastic.** Different `rng_seed` values give different
  results. Differences should be small for well-conditioned problems and
  larger when the target is hard to achieve.
- **Feasibility analysis uses the point-estimate subject.** The Monte Carlo
  ensemble has variability around this; the optimizer handles it via p90
  constraints.
- **The regularizer weights** (`lambda_drinks`, `lambda_smooth`) are
  hand-tuned and exposed as parameters.
- **Duration bucketing.** Durations are chosen from a fixed set — fine for
  the PK, but visible in the output ("over 3 min" / "over 25 min").
- **This models pharmacokinetics, not behavioral impairment**, and is a
  modeling toy — not medical or safety advice.
