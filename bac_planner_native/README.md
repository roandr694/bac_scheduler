# NightCurve Native

This folder is a separate native iPhone project. It keeps the original web
project intact.

## Structure

```text
bac_planner_native/
  backend/          Copied Python backend kept as a math/reference copy
  brand/            Source logo/icon artwork
  ios/BACPlanner/   Offline SwiftUI iPhone app
```

## Run The App

1. Open `ios/BACPlanner/BACPlanner.xcodeproj` in Xcode.
2. Select the `BACPlanner` app scheme.
3. Run on an iPhone Simulator or a physical iPhone.

The iOS app does not need the Flask backend. Calculations run on-device and
saved plans/results are written to local app storage.

## What Changed

- Product name: `NightCurve`.
- Tabs: `Plan`, `Setup`, and `Library`.
- No login, account, backend URL, or network permission.
- Native Swift calculation engine for biology, simulation, feasibility, and optimization.
- Local saved editable plans and read-only calculated results.
- Previously calculated results remain visible after edits and are marked out of date until `Build Plan` runs again.
- Nightlife-style app icon and in-app logo assets are in the asset catalog.

## On-Device Calculation Differences

NightCurve uses the same core planning model as the Python/web version:

- Watson/Widmark biology conversion.
- Meal and first-pass modifiers.
- One stomach compartment per drink event.
- RK4 BAC simulation.
- Monte Carlo p10/p50/p90 trajectories.
- Target-curve tracking on median BAC.
- BAC upper-limit penalty on p90.
- Visible after-night taper rules.

The iPhone app does not run Python CMA-ES. It uses a Swift optimizer built for
local execution:

- A bounded diagonal evolution search instead of full CMA-ES covariance search.
- Warm-start candidates derived from the drawn curve.
- A smaller common-random search ensemble for speed.
- Slot-level local refinements for drink/no-drink, drink choice, amount,
  duration, and coordinated timing moves.
- Final candidate selection using the selected quality preset's verification
  ensemble.

Because of this, iPhone and computer results should be close but not identical.
They use the same model and objective, but different optimizers, random number
generators, sample counts, and floating-point implementations.

## Quality Presets

| Preset | Slot size | Search samples | Verification samples | Iterations | Population | Use |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Quick | 20 min | 6 | 8 | 16 | 16 | Fast preview while changing settings. |
| Standard | 15 min | 8 | 24 | 28 | 22 | Default balance for normal use. |
| High | 15 min | 12 | 40 | 36 | 24 | Better target tracking, slower. |

The displayed result is always generated from the verification ensemble. Search
samples are only used internally while evaluating candidate schedules.

## Limitations

- On-device optimization does not prove a global optimum. It searches a mixed
  discrete/continuous schedule space within the chosen preset budget.
- Quick mode can be rough and may miss difficult early-rise or long-plateau
  targets.
- High mode tracks better but can take noticeably longer on older iPhones.
- More phases and larger drink menus increase the search dimension.
- Uncertainty bands are noisier than a large desktop/backend verification run,
  especially in Quick mode.
- If the target curve is physiologically or structurally infeasible, the result
  still cannot follow it exactly.
- Saved calculated results are snapshots. Loading an old result shows the graph
  exactly as it was calculated, even if the optimizer improves later.

## Notes

The copied Python backend remains in `backend/` as a reference and deployment
artifact for the earlier web version. The native app target does not reference
or call it.

For deeper math details and the native optimizer comparison, see
`../docs/math_algorithms_and_decision_model.md`.
