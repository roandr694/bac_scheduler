# NightCurve · BAC Scheduler

NightCurve simulates how a schedule tracks a drawn blood alcohol concentration (BAC) curve. You choose the profile, meal, phases, available drinks, target and modeled limits. The results include the selected schedule, median trajectory, p10–p90 band and tracking error. This is an exploratory pharmacokinetic model. Its output cannot establish actual BAC, impairment or fitness to drive.

## Run on a computer

From the repository root, use Python 3.10+, Swift 6 and Make. The first planner request builds the local engine. To compile it up front and launch the browser app:

```sh
python -m pip install -r requirements.txt
make engine
python stage4/app.py
```

Open <http://localhost:5000>. The browser app stores accounts and saved plans in SQLite. Set `BAC_SCHEDULER_DB` to use another database. For login sessions to survive a server restart, supply a persistent private `BAC_SCHEDULER_SECRET`. The local server otherwise creates a fresh signing key on startup.

## Run from code

The Flask app, desktop CLI and iPhone app use the same Swift calculation sources. A snapshot contains the profile, phases, custom drinks, constraints, anchors, taper goal and quality preset. This Python example runs the same calculation as **Build Plan** on the iPhone:

```python
from planner import run_planner

plan = run_planner(operation="defaults")
plan["quality"] = "standard"  # quick, standard or high
result = run_planner(plan)
print(result["diagnostics"])
```

The CLI reads and writes JSON, so you can save a reproducible input and rerun it:

```sh
make engine
.build/nightcurve defaults > plan.json
.build/nightcurve analyze < plan.json
.build/nightcurve optimize < plan.json > result.json
```

The `regenerate` operation returns replacement anchors after a timeline change. A saved iPhone result contains its original input under `snapshot`. For the same inputs and quality, compare schedule times, drink keys, amounts, trajectories and diagnostics. Result IDs and timestamps identify individual runs. Floating-point results can vary with compiler and architecture.

## Run on iPhone

Open `bac_planner_native/ios/BACPlanner/BACPlanner.xcodeproj` in Xcode, select **BACPlanner**, then run on an iPhone or simulator. The app works offline and keeps its library on-device. Previously saved results retain their original calculations. See [the native app guide](bac_planner_native/README.md).

## Decision model

The search evaluates candidate schedules against the target using weighted median tracking error, drink count and trajectory smoothness. Events cannot overlap or cross the end of their phase. Each simulation splits integration steps at pour boundaries so even a sub-minute event delivers its full scheduled mass.

The final selection reevaluates candidates on a larger stratified ensemble. It checks the pointwise p90 curve against the ceiling and, when enabled, the terminal target. The empty schedule is a feasible baseline. The chart and diagnostics use this same final ensemble. Quality presets change the search budget and ensemble size. The search is heuristic, and each preset can find a different local optimum. See [the equations, assumptions and search method](docs/math_algorithms_and_decision_model.md).

## Independent Python reference

The original scientific API remains available in `biology.py`, `dynamics.py`, `simulator.py`, `feasibility.py` and `optimizer.py`. Existing scripts can continue to call `optimize_schedule` for experiments with CMA-ES, custom seeds, sample counts and objective weights. For parity with the app, use `run_planner`. From the parent directory both are available through `import bac_scheduler`.

## Docker

Build from the repository root. The image includes the compiled Linux engine. Supply a private signing key through your environment:

```sh
docker build -t nightcurve .
docker run --rm -p 127.0.0.1:8000:8000 -e BAC_SCHEDULER_SECRET \
  -v nightcurve-data:/data nightcurve
```

## Verification

Run `python -m unittest discover -s tests -v` from the root. The suite exercises the web API, saved state, short-pour mass conservation, phase boundaries, scientific diagnostics and numerical parity with the native engine. In Xcode, run the NightCurveTests target for the native checks.
