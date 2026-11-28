# Stage 4 — Local planner app

A browser-based local app for setting up profiles, night phases, drink options,
and target BAC curves, then having the optimizer find a matching drink schedule.

## Requirements

```
python -m pip install -r requirements.txt
make engine
```

The backend uses Flask, SQLite, SQLAlchemy, and Werkzeug password hashing. The
frontend is vanilla HTML/CSS/JS.

## Running

From inside the project folder:

```
python stage4/app.py
```

Then open **http://localhost:5000** in your browser.

Use Swift 6 and Make, or run the prebuilt engine in the [root Docker setup](../README.md#docker).

## What the app stores

The app stores local data in `bac_scheduler.sqlite3`:

- Accounts with local username/password login
- Reusable biology and meal profiles
- Custom drink definitions
- Saved night plans with a profile snapshot, quality, constraints, terminal goal, anchors and phases
- Ordered plan phases with duration, mode, style, and drink menu

On first account creation, the backend creates one default profile and one
default plan equivalent to the original pregame → Uber → nightclub setup.

## How it works

**On load** the frontend calls `/api/config`. Anonymous users can still edit and
optimize an unsaved planner state. Logged-in users also receive their saved
profiles, plans, and custom drinks.

**In the setup panel** you edit the current profile, phase structure, drink
menus, constraints, and terminal goal. Changing setup marks the curve as stale
and offers **Regenerate curve**; it does not overwrite manual curve edits.

**In the curve workspace** you drag circular anchors up and down to sculpt the
target BAC curve. Phase backgrounds are generated from the editable phase list.
You cannot exceed the configured safety ceiling.

The **End-of-plan goal** control explains how the optimizer treats the
post-night window:

- **Curve Only** matches the curve you drew and does not require a final BAC.
- **Lower After Night** analyzes a taper toward 0.05%.
- **Very Low Later** analyzes a longer taper toward 0.02%.

A taper becomes enforced when the submitted curve reaches the selected terminal target within the configured tolerance. **Use suggested curve** applies the proposed anchors. This
keeps the drawn curve as the primary objective and prevents a hidden terminal
constraint from silently pulling the optimized result away from your intent.

**On optimize** the backend runs the shared NightCurve engine at the selected quality. The result panel shows:

- Actual simulated BAC (median + p10-p90 uncertainty band)
- Your target curve overlaid as a dashed line
- Diagnostics: peak BAC, terminal BAC, tracking error, number of drinks
- The drink schedule as a time-ordered list

## Files

```
stage4/
  app.py            Flask API, validation, planner-to-optimizer adapter
  store.py          SQLAlchemy models and SQLite session helpers
  engine.py         Browser/native JSON conversion
  README.md         this file
  static/
    index.html      page layout
    app.css         styling
    app.js          interactive logic (drag, render, API calls)
```

## Known limitations

- **Local accounts only.** This is not production auth: no email verification,
  password reset, rate limiting, or deployment hardening.
- **Calculation is explicit.** Edit the curve and click Optimize to see a new result.
- **Anchor times are fixed.** You can only drag BAC (vertical), not time
  (horizontal). Anchor positions come from the phase structure and regenerated
  curve defaults.
- **Single-user local server.** This is a developer tool, not something
  you'd expose on the open internet.
