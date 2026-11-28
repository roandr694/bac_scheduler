# NightCurve for iPhone

Open `ios/BACPlanner/BACPlanner.xcodeproj`, select the **BACPlanner** scheme, then run on an iPhone or simulator. Run the **NightCurveTests** test target from Xcode to verify the native calculations.

**Plan** lets you draw and calculate a target curve. **Setup** controls the profile, phases, drink menus, quality and boundaries. **Library** stores editable plans and calculated snapshots. Editing inputs marks an existing result out of date. Build the plan again to calculate with the current engine.

The app runs offline. The browser server and desktop CLI compile the same `Models.swift` and `NightCurveEngine.swift` files. Each platform stores its own library. The input needed to reproduce a calculation is the result's `snapshot`.

| Preset | Slot size | Search samples | Final samples | Maximum iterations | Population | Refinement leaders |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Quick | 15 min | 24 | 48 | 18 | 20 | 3 |
| Standard | 15 min | 30 | 72 | 28 | 24 | 4 |
| High | 15 min | 36 | 96 | 30 | 28 | 5 |

The optimizer searches from several initial schedules, refines promising candidates and enforces the modeled constraints on its final ensemble. Higher quality spends more computation. Search quality depends on the target and available drinks.

The active icon and logo live in the app's asset catalog. The 1024 px icon also serves as the source artwork. See the [computer setup](../README.md) and [decision model](../docs/math_algorithms_and_decision_model.md).
