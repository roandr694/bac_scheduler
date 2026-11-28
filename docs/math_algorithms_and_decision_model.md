# BAC Planner Math, Algorithms, and Decision Model

This document explains the planner as a mathematical and decision-making
model. The focus is the pharmacokinetic model, feasibility reasoning,
optimization objective, uncertainty handling, and why the optimizer may or may
not follow a drawn target curve.

This is a planning model, not medical advice, not impairment advice, and not a
tool for deciding whether anyone is safe to drive.

## 1. Core Idea

The planner separates intent from execution.

- The user expresses intent as a target BAC curve over time.
- The planner converts user-specific biology and meal context into kinetic
  parameters.
- The optimizer searches for drink timing, drink type, amount, and duration.
- A Monte Carlo ensemble measures uncertainty around the point-estimate model.
- Safety constraints are evaluated on an upper percentile trajectory, while
  curve matching is evaluated on the median trajectory.

```mermaid
flowchart LR
  A["User intent: target BAC curve"] --> D["Optimization objective"]
  B["Biology and meal context"] --> C["PK parameter model"]
  E["Night phases and drink menus"] --> F["Decision slots"]
  C --> G["Monte Carlo simulation"]
  F --> H["Candidate drink schedule"]
  H --> G
  G --> D
  I["Safety ceiling and terminal goal"] --> D
  D --> J["Selected schedule and diagnostics"]
```

The optimizer is not simply trying to maximize drinking or hit a single peak.
It is solving a constrained tracking problem: find a schedule $s$ such that the
simulated BAC follows $b^\star(t)$ without violating safety constraints.

Here, $b^\star(t)$ is the user-drawn target curve.

## 2. Units and State Variables

The model uses hours for time and grams for ethanol mass.

| Symbol | Meaning |
| --- | --- |
| $t$ | time in hours from the start |
| $S_i(t)$ | grams of ethanol in the stomach compartment for drink event $i$ |
| $B(t)$ | grams of ethanol in blood/systemic circulation |
| $F(t)$ | dimensionless stomach food buffer |
| $V_d$ | apparent distribution volume in liters |
| $C(t)$ | blood ethanol concentration in g/L |
| $b(t)$ | BAC in percent |
| $u_i(t)$ | pour/input rate for drink event $i$, in grams/hour |
| $k_{a,i}$ | absorption rate constant for drink event $i$, in $h^{-1}$ |

The concentration and BAC conversions are:

$$ C(t) = \frac{B(t)}{V_d} $$

$$ b(t) = \frac{C(t)}{10} $$

The factor of $10$ appears because $0.08\%$ BAC corresponds approximately to
$0.8 \mathrm{\ g/L}$.

## 3. From Body Profile to Distribution Volume

The first step is estimating total body water, then converting that into an
apparent ethanol distribution volume.

For males:

$$ TBW = 2.447 - 0.09516A + 0.1074H + 0.3362W $$

For females:

$$ TBW = -2.097 + 0.1069H + 0.2466W $$

where:

- $A$ is age in years
- $H$ is height in centimeters
- $W$ is body weight in kilograms
- $TBW$ is total body water in liters

The Widmark-style distribution ratio is:

$$ r = \frac{TBW}{0.806W} $$

and the distribution volume is:

$$ V_d = Wr $$

Interpretation:

- Higher $V_d$ spreads the same ethanol mass through a larger volume, reducing
  predicted BAC.
- Lower $V_d$ concentrates the same ethanol mass into a smaller volume,
  increasing predicted BAC.
- Age, height, sex, and weight affect BAC mainly through this distribution
  calculation.

## 4. Ethanol Content of Drinks

Each drink has a volume, ABV, absorption rate, carbonation multiplier, and
natural sipping time.

The ethanol mass in a serving is:

$$ G = V_{\mathrm{ml}} \cdot ABV \cdot \rho_{\mathrm{ethanol}} $$

with:

$$ \rho_{\mathrm{ethanol}} = 0.789 \mathrm{\ g/ml} $$

Standard drinks are:

$$ SD = \frac{G}{14} $$

where $14$ grams is the US standard-drink definition.

The effective drink-specific baseline absorption constant is:

$$ k_a = k_{a,\mathrm{base}} \cdot c $$

where $c$ is the carbonation factor.

This matters because two drinks with the same ethanol mass can produce different
curves:

- A fast drink has larger $k_a$, producing a steeper rise and earlier peak.
- A slow drink has smaller $k_a$, spreading absorption across more time.
- Carbonated drinks can move ethanol into the blood faster.

## 5. Compartment Model

The model gives each scheduled drink its own stomach compartment. That is the
central modeling choice that lets beer, wine, mixed drinks, champagne, and shots
retain their own absorption behavior after they are placed into the same night.

```mermaid
flowchart LR
  D1["Drink event 1: stomach S1"] -->|ka1 modified by food| ABS["Absorption sum"]
  D2["Drink event 2: stomach S2"] -->|ka2 modified by food| ABS
  D3["Drink event n: stomach Sn"] -->|kan modified by food| ABS
  F["Food buffer F"] -->|slows absorption| ABS
  ABS -->|first-pass fraction removed| B["Blood ethanol B"]
  B -->|Michaelis-Menten elimination| OUT["Metabolized ethanol"]
  B --> C["BAC trajectory"]
```

For drink event $i$:

$$ \frac{dS_i}{dt} = u_i(t) - k_{a,i}^{\mathrm{eff}}(t)S_i(t) $$

The food-modulated absorption constant is:

$$ k_{a,i}^{\mathrm{eff}}(t) = \frac{k_{a,i}}{1 + \alpha F(t)} $$

where $\alpha$ controls how strongly food slows absorption.

The food buffer decays as:

$$ \frac{dF}{dt} = -k_F F(t) $$

The starting food buffer depends on meal size, meal composition, and time since
the meal:

$$ F(0) = F_{\mathrm{meal}} e^{-k_F h} $$

where $h$ is hours since the meal.

The fixed one-minute output grid includes internal RK4 substeps at every pour start and end. Each substep holds intake constant at its interior value for all four RK stages. This preserves the scheduled input mass across discontinuities.

The blood ethanol equation is:

$$ \frac{dB}{dt} = (1 - f_{\mathrm{fp}}) \sum_i k_{a,i}^{\mathrm{eff}}(t)S_i(t) - E(C) $$

where $f_{\mathrm{fp}}$ is the first-pass fraction and $E(C)$ is hepatic
elimination.

The elimination model is Michaelis-Menten:

$$ E(C) = V_{\max}\frac{C}{K_m + C} $$

This creates nonlinear decay:

- At higher concentrations, elimination approaches $V_{\max}$.
- At lower concentrations, elimination slows relative to a constant-rate model.
- Therefore the time from $0.08\%$ to $0.02\%$ is not exactly a straight-line
  extrapolation.

## 6. Metabolism, Tolerance, and Age

The model estimates a baseline maximum elimination rate, then adjusts it.

The weight-scaled baseline is approximately:

$$ V_{\max} = V_{\max,0} \left(\frac{W}{75}\right)^{0.7} \cdot m_{\mathrm{tol}} \cdot m_{\mathrm{age}} $$

Conceptually:

- $V_{\max,0}$ differs by sex.
- $m_{\mathrm{tol}}$ increases metabolic capacity for heavier drinking history.
- $m_{\mathrm{age}}$ reduces clearance after age 40, with a floor.

The tolerance term is metabolic only. It does not imply reduced behavioral
impairment at a given BAC.

## 7. Uncertainty Model

The planner does not treat the profile-derived subject as exact. It creates a
Monte Carlo ensemble around the point estimate.

For a parameter $\theta$, the generic sampling pattern is:

$$ \theta^{(j)} = \theta_0 \exp(\epsilon_j), \qquad \epsilon_j \sim \mathcal{N}(0, \sigma_\theta^2) $$

Parameters sampled this way include:

- $V_d$ for body-composition uncertainty
- $V_{\max}$ for metabolism uncertainty
- first-pass fraction
- food emptying rate
- food slowing strength

For a candidate schedule $s$, the simulator produces an ensemble:

$$ \{b^{(1)}_s(t), b^{(2)}_s(t), \ldots, b^{(N)}_s(t)\} $$

From that ensemble, the planner derives:

$$ b_{50,s}(t) = P_{50}\left(\{b_s^{(j)}(t)\}_{j=1}^{N}\right) $$

$$ b_{90,s}(t) = P_{90}\left(\{b_s^{(j)}(t)\}_{j=1}^{N}\right) $$

where $P_{50}$ and $P_{90}$ mean the 50th and 90th percentiles across the
Monte Carlo ensemble.

Decision rationale:

- Median BAC is used for curve tracking because it is less noisy and better
  represents the typical modeled outcome.
- The 90th percentile is used for constraints because it represents an upper
  uncertainty band.

This is why a plan can look close in the median but still be rejected or
penalized if the upper percentile crosses the ceiling.

## 8. The Target Curve

The user's curve is a set of anchors:

$$ \mathcal{A} = \{(t_k, b_k, w_k)\}_{k=1}^K $$

where:

- $t_k$ is anchor time
- $b_k$ is desired BAC
- $w_k$ is optional importance weight

Between anchors, the target is linearly interpolated:

$$ b^\star(t) = I_b\left(t; \{(t_k,b_k)\}_{k=1}^{K}\right) $$

Weights are also interpolated:

$$ w(t) = I_w\left(t; \{(t_k,w_k)\}_{k=1}^{K}\right) $$

where $I_b$ and $I_w$ are piecewise-linear interpolation functions for BAC and
importance weights.

This makes the drawn curve the primary source of intent. The optimizer does not
pick a hidden night shape; it tries to track the curve the user gave it.

```mermaid
flowchart LR
  A1["Anchor 1: time and BAC"] --> L["Piecewise-linear target"]
  A2["Anchor 2: time and BAC"] --> L
  A3["Anchor 3: time and BAC"] --> L
  A4["Anchor n: time and BAC"] --> L
  L --> T["Target curve"]
  L --> W["Importance weights"]
```

## 9. Night Phases as Decision Boundaries

The night is divided into phases. Each phase defines what decisions are allowed,
not what the final answer must be.

| Phase mode | Mathematical meaning |
| --- | --- |
| `zero` | No alcohol event can be placed in this interval. |
| `continuous` | The optimizer may choose drink type, grams, and duration. |
| `discrete` | The optimizer chooses drink type, but the amount is one serving. |

A phase is divided into fixed decision slots. Each nonzero slot can either place
a drink or remain empty.

```mermaid
flowchart LR
  P1["Phase 1"] --> S11["slot"]
  P1 --> S12["slot"]
  P2["Zero phase"] --> Z1["forced empty"]
  P3["Phase 3"] --> S31["slot"]
  P3 --> S32["slot"]
  P3 --> S33["slot"]
```

For each slot $q$, the optimizer chooses:

$$ z_q = (\ell_q, d_q, g_q, r_q) $$

where:

- $\ell_q$ controls whether a drink fires.
- $d_q$ controls which drink is selected from the allowed menu.
- $g_q$ controls grams in continuous mode.
- $r_q$ controls duration bucket in continuous mode.

The fire decision is based on a logistic transform:

$$ p_q = \frac{1}{1 + e^{-\ell_q}} $$

A drink is placed if:

$$ p_q \ge 0.5 $$

Drink choice is based on a softmax over available options:

$$ P(\mathrm{drink}=m) = \frac{e^{d_{q,m}}}{\sum_j e^{d_{q,j}}} $$

The final decoded drink is the highest-probability option.

In continuous mode, grams are mapped between a minimum and maximum serving
fraction:

$$ G_q = G_{\min} + x_q(G_{\max}-G_{\min}) $$

In discrete mode:

$$ G_q = G_{\mathrm{serving}} $$

The no-overlap rule prevents simultaneous drinking events. If a drink is still
being consumed, a later overlapping event is skipped.

## 10. Fitness Function

The optimizer minimizes a scalar fitness:

$$ J(s) = J_{\mathrm{track}}(s) + J_{\mathrm{peak}}(s) + J_{\mathrm{terminal}}(s) + J_{\mathrm{drinks}}(s) + J_{\mathrm{smooth}}(s) $$

### 10.1 Tracking Error

The tracking term compares the median simulated BAC to the target curve:

$$ J_{\mathrm{track}}(s) = \int w(t) \left(100\left[b_{50,s}(t)-b^\star(t)\right]\right)^2 dt $$

The factor $100$ converts BAC-percent units into more numerically meaningful
points. A $0.01\%$ BAC miss becomes roughly one unit before squaring.

### 10.2 Safety Ceiling Penalty

The search uses a quadratic hinge penalty. Final selection excludes every candidate whose verified pointwise p90 exceeds the ceiling.

$$ J_{\mathrm{peak}}(s) = \lambda_{\mathrm{hard}} \left(100\left[ \max_t b_{90,s}(t) - b_{\max} \right]_+\right)^2 $$

where:

$$ [x]_+ = \max(0,x) $$

and $b_{\max}$ is the configured ceiling.

### 10.3 Terminal Penalty

When a terminal goal is enforced:

$$ J_{\mathrm{terminal}}(s) = \lambda_{\mathrm{hard}} \left(100\left[ b_{90,s}(T) - b_T \right]_+\right)^2 $$

where:

- $T$ is the final simulated time.
- $b_T$ is the terminal target.

When terminal mode is "curve only", or when the terminal goal is only advisory,
this term is zero:

$$ J_{\mathrm{terminal}}(s) = 0 $$

### 10.4 Drink Count Penalty

The optimizer mildly prefers simpler schedules:

$$ J_{\mathrm{drinks}}(s) = \lambda_D n_s $$

where $n_s$ is the number of scheduled drink events.

This is intentionally soft. A schedule with more drinks can still win if it
tracks the target materially better.

### 10.5 Smoothness Penalty

The optimizer mildly discourages jagged median trajectories:

$$ J_{\mathrm{smooth}}(s) = \lambda_S \sum_k \left|b_{50,s}(t_{k+1}) - b_{50,s}(t_k)\right| $$

This term is not meant to override intent. It is a tie-breaker against
unnecessarily oscillatory schedules.

## 11. Why Median Tracking and P90 Constraints Are Split

Using the same percentile for every decision would create bad tradeoffs.

If the optimizer tracked $b_{90}(t)$ to the target, the typical outcome would
often undershoot the user curve. If it constrained only the median, the upper
uncertainty band could cross the ceiling.

The planner therefore uses $b_{50}(t)$ as the tracking signal and $b_{90}(t)$
as the constraint signal.

This means the optimizer asks:

> What schedule gives a typical trajectory close to the user's intent while
> keeping the upper modeled trajectory under the hard ceiling?

## 12. Feasibility Analysis

Optimization is expensive, so the planner performs analytical reasoning before
or alongside the global search.

The instantaneous elimination rate in BAC-percent units is:

$$ R(b) = \frac{1}{10V_d} V_{\max} \frac{10b}{K_m + 10b} $$

The time required to decay from $b_0$ to threshold $b_T$ is:

$$ \tau(b_0 \to b_T) = \int_{b_T}^{b_0} \frac{db}{R(b)} $$

For positive $b_T < b_0$, integrating the elimination-only equation gives $\tau=(V_d/V_{\max})[10(b_0-b_T)+K_m\ln(b_0/b_T)]$. Ongoing absorption can extend the time observed in the full simulation.

The max sustainable plateau is the largest $b$ such that:

$$ \tau(b \to b_T) \le \Delta_T $$

where $\Delta_T$ is the available terminal window.

The max one-shot peak is more generous. If a peak occurs before the active
night ends, there is extra active-time decay before the terminal window:

$$ \tau(b_{\mathrm{peak}} \to b_T) \le \Delta_T + \Delta_{\mathrm{remaining\ active}} $$

```mermaid
flowchart TB
  A["Terminal target bT"] --> B["Choose available decay window"]
  B --> C["Binary search candidate BAC b"]
  C --> D["Compute decay time from b to bT"]
  D --> E{"Is decay time within window?"}
  E -->|Yes| F["Candidate is feasible"]
  E -->|No| G["Candidate is too high"]
  F --> H["Raise lower bound"]
  G --> I["Lower upper bound"]
  H --> C
  I --> C
```

The approximate drink budget is based on steady-state elimination at a target
BAC:

$$ G_{\max} \approx \frac{ V_{\max}\frac{C^\star}{K_m+C^\star} }{ 1-f_{\mathrm{fp}} } D $$

where:

- $C^\star = 10b^\star$
- $D$ is active drinking duration
- $f_{\mathrm{fp}}$ is first-pass fraction

The corresponding standard-drink estimate is:

$$ SD_{\max} \approx \frac{G_{\max}}{14} $$

This is a rough sanity check, not a final schedule. It ignores many timing
details that the simulator later accounts for.

## 13. Terminal Goals as Decision Rules

The planner distinguishes the user's drawn curve from optional post-night
taper preferences.

```mermaid
flowchart LR
  A["Selected terminal preset"] --> B{"Curve Only mode?"}
  B -->|Yes| C["No terminal penalty"]
  B -->|No| D["Estimate decay time to advisory target"]
  D --> E{"Does the drawn curve taper enough?"}
  E -->|Yes| F["Terminal target can be enforced"]
  E -->|No| G["Show suggested taper and keep original curve"]
```

The key rule is: do not silently replace $b^\star(t)$.

If the user chooses an advisory goal such as $0.05\%$ or $0.02\%$, the planner
computes whether the current drawn curve is consistent with that terminal
target at the shown horizon.

If the drawn curve remains too high:

$$ b^\star(T) > b_T + \epsilon $$

then the planner shows a taper suggestion, but the optimizer still follows the
curve unless the user adopts the taper.

This prevents a hidden terminal constraint from pulling the optimized result
away from the visible target.

## 14. Suggested Taper Logic

A suggested taper preserves the user's active-night intent as much as possible,
then appends or adjusts a final decay anchor.

Let:

- $T_A$ be the end of the active night.
- $T_E$ be the effective terminal horizon.
- $b_T$ be the advisory terminal target.
- $b^\star(T_A)$ be the drawn BAC at active end.

The taper keeps anchors before $T_A$, adds or adjusts the active-end anchor,
and adds:

$$ (T_E, b_T) $$

The active-end BAC is capped below the safety ceiling:

$$ b_A = \min\left(b^\star(T_A), 0.95b_{\max}\right) $$

The suggested curve is therefore a visible alternative objective, not a hidden
constraint.

## 15. Global Optimization Strategy

The search space is mixed and awkward:

- Whether a drink happens is discrete.
- Drink identity is categorical.
- Serving size is continuous in some phases.
- Duration is bucketed.
- The objective requires simulating nonlinear ODEs under uncertainty.

Gradient-based optimization is not a good fit because small vector changes can
create discontinuous schedule changes. The planner therefore uses a global
evolution strategy.

```mermaid
flowchart TB
  A["Initialize population around a warm start"] --> B["Decode each vector into a schedule"]
  B --> C["Simulate each schedule across the MC ensemble"]
  C --> D["Compute tracking, constraints, and regularizers"]
  D --> E["Rank candidates by fitness"]
  E --> F["Update search distribution"]
  F --> G{"Stopping rule met?"}
  G -->|No| B
  G -->|Yes| H["Verify best schedule with fresh ensemble"]
```

The warm start biases slots toward firing when the target curve is high and
against firing when the target curve is low:

$$ \ell_q \approx -1.5 + 3 \frac{b^\star(t_q)}{\max_t b^\star(t)} $$

This does not prescribe the final schedule. It gives the search a useful first
guess: drink opportunities should be more likely near the parts of the curve
where the user asks for higher BAC.

## 16. Shared optimization engine

The iPhone app calls the Swift engine directly. The browser and desktop Python interface pass a serialized snapshot to a CLI compiled from those same sources. The scientific Python API also exposes the original CMA-ES implementation for experiments.

1. Build the same decision slots from the night timeline.
2. Draw a stratified (low-variance) Monte Carlo ensemble of the subject.
3. Create several warm-start schedules from the drawn target curve.
4. Search with a cross-entropy / diagonal evolution strategy on a small
   stratified search ensemble (common random numbers across a generation).
5. Polish several distinct candidate basins with local coordinate refinement
   (drink/no-drink, drink type, amount, duration, and coordinated slot moves).
6. Select the finalist and render the displayed trajectory on a larger
   stratified ensemble — the schedule shown is the one that scored best on it.

```mermaid
flowchart TB
  A["Drawn target curve"] --> B["Warm-start candidate schedules"]
  B --> C["Cross-entropy / diagonal search (small stratified ensemble)"]
  C --> E["Candidate archive"]
  E --> F["Multi-basin local refinement"]
  F --> G["Finalists"]
  G --> H["Selection + display on larger stratified ensemble"]
  H --> I["Displayed schedule and bands"]
```

### 16.1 The Search Distribution

The native method uses a diagonal search distribution. It adapts each decision
dimension independently, then compensates for missing full covariance with
targeted local moves. The most important local move is a coordinated slot shift:
it can move a drink decision earlier or later while turning the old slot off.
This matters because changing one slot at a time can get stuck in late-heavy
schedules.

Conceptually:

$$ x_q = (\ell_q, d_q, g_q, r_q) $$

The native search samples:

$$ x_{q,k}^{\mathrm{new}} = \mathrm{clip}\left(\mu_{q,k} + \sigma_{q,k} \epsilon,\ l_{q,k},\ u_{q,k}\right) $$

where:

- $\mu_{q,k}$ is the current mean for one decision variable.
- $\sigma_{q,k}$ is that variable's search width.
- $\epsilon \sim \mathcal{N}(0,1)$.
- $l_{q,k}$ and $u_{q,k}$ are the same bounds used by the schedule encoding.

After scoring a population, the best (elite) candidates update the mean and
search widths. This is a bounded cross-entropy / diagonal CMA-style method rather
than full CMA-ES.

### 16.2 Stratified Uncertainty Sampling

Earlier on-device versions drew the subject-uncertainty ensemble independently
and used very small sample counts, so the percentiles that drive the objective —
the $b_{50}$ we track and the $b_{90}$ we constrain — were dominated by sampling
noise. The optimizer then partly chased that noise, and more compute did not
reliably help.

The native engine now draws each uncertain parameter with **stratified
(Latin-hypercube) sampling**. For a parameter $\theta$ with log-normal spread
$\sigma_\theta$ and $N$ samples, it forms one draw per equal-probability stratum:

$$ u_i = \frac{i + \xi_i}{N}, \quad \xi_i \sim \mathcal{U}(0,1), \quad i = 0,\dots,N-1 $$

$$ \theta^{(i)} = \theta_0 \exp\!\big(\sigma_\theta\, \Phi^{-1}(u_i)\big) $$

where $\Phi^{-1}$ is the inverse standard-normal CDF and the strata are shuffled
independently across parameters. The marginal distribution of each parameter is
unchanged — only its coverage is even — so for the same $N$ the percentile
estimates are far less noisy than independent draws.

### 16.3 Two Consistent Stratified Ensembles

The app keeps a small search ensemble for the inner loop (thousands of
evaluations) and a larger one for the finalists and the displayed trajectory.
Search and final rankings can differ. The selector compares complete candidates and includes a zero-intake baseline. Only finalists satisfying the modeled peak and enforced terminal limits enter the final fitness comparison. The reported schedule, diagnostics and displayed percentiles use the same selected ensemble.

A vectorized RK4 integrator advances the whole ensemble in one contiguous buffer
with reused scratch (no per-step allocation), which is what makes these larger
ensembles affordable on-device.

Current native presets:

| Preset | Slot size | Search samples | Selection samples | Iterations | Population | Refine basins | Practical meaning |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Quick | 15 min | 24 | 48 | 18 | 20 | 3 | Fast preview; useful for exploring settings. |
| Standard | 15 min | 30 | 72 | 28 | 24 | 4 | Default balance for normal use. |
| High | 15 min | 36 | 96 | 30 | 28 | 5 | Largest search budget. |

### 16.4 Reproducibility and limits

The shared engine uses fixed seeds for search sampling, final sampling and candidate generation. Equal inputs and quality select the same algorithm on every interface. Saved snapshot IDs and dates are independent of the calculation. Platform math libraries can introduce floating-point differences.

Each preset searches a finite set of candidates and draws a different ensemble. A larger budget does not guarantee a better score. The reported p90 is pointwise at the simulation grid times and describes model uncertainty. Saved results retain the calculation made by their original engine version.

## 17. Why the Optimized Curve May Not Match the Target

A mismatch does not necessarily mean the search failed. It can mean the target
is inconsistent with the constraints or phase structure.

Common causes:

### 17.1 The Target Rises Faster Than Absorption Allows

Even a fast drink enters blood through absorption dynamics:

$$ \frac{dS_i}{dt} = u_i(t) - k_{a,i}^{\mathrm{eff}}S_i(t) $$

If food is high, $k_{a,i}^{\mathrm{eff}}$ is smaller. The target may demand a
rise before the physiology can deliver one.

### 17.2 The Target Holds a Plateau Above Sustainable Metabolism

To hold a plateau at BAC $b$, incoming absorbed ethanol must roughly balance:

$$ E(10b) = V_{\max} \frac{10b}{K_m + 10b} $$

If available drinks, phase timing, or safety constraints prevent that balance,
the optimizer will undershoot.

### 17.3 The P90 Safety Ceiling Overrides Median Tracking

The objective can prefer a lower median if a closer median would cause:

$$ \max_t b_{90,s}(t) > b_{\max} $$

The user sees this as the blue result line staying below the orange target.
Mathematically, the optimizer is avoiding a large hard-penalty term.

### 17.4 The Terminal Goal Conflicts With the Drawn Curve

If a final target is enforced, a high late-night target can be impossible:

$$ \tau(b^\star(T_A) \to b_T) > T_E - T_A $$

The improved decision rule is to make this visible and advisory unless the
curve itself includes the taper.

### 17.5 Phase Menus Restrict the Control Set

The optimizer can only choose drinks allowed in a phase. A curve may be
achievable with fast drinks but not with slow drinks, or achievable with
continuous sipping but not discrete full servings.

### 17.6 No-Overlap and Duration Rules Limit Density

A candidate drink can be skipped if it overlaps an existing drink. This prevents
unrealistic simultaneous consumption but also limits how quickly the optimizer
can add ethanol.

## 18. Decision Philosophy

The planner uses several deliberate decision rules.

### User intent is primary

The target curve is the objective. Terminal taper suggestions are optional
unless incorporated into the curve.

### Safety ceiling is hard

A quadratic penalty guides the search. The final feasibility check rejects a candidate if its modeled pointwise p90 crosses the configured ceiling.

### Terminal goals are visible

The planner should not hide a final-BAC constraint. If a lower terminal goal is
selected, the user should see what that means and how much taper time is needed.

### Feasibility should be explained before optimization

Closed-form decay and plateau estimates tell the user whether their curve is
likely achievable before waiting for a stochastic optimizer.

### The optimizer should prefer simple schedules, but not at the expense of the target

Drink-count and smoothness penalties are regularizers. They shape tie-breaks;
they are not the main objective.

## 19. Reading the Diagnostics

| Diagnostic | Mathematical interpretation |
| --- | --- |
| Peak BAC (p90) | $\max_t b_{90,s}(t)$ |
| Final BAC (p90) | $b_{90,s}(T)$ |
| Tracking error | Time-integrated weighted squared error between $b_{50,s}(t)$ and $b^\star(t)$ |
| Drinks | Number of scheduled events |
| Standard drinks | $\sum_i G_i / 14$ |
| Terminal violation | Quadratic hinge penalty from $b_{90,s}(T) > b_T$ |
| Safety status | Whether $\max_t b_{90,s}(t) \le b_{\max}$ |

## 20. Conceptual Summary

The planner is best understood as a constrained stochastic optimal-control
problem:

$$ \min_s \int w(t) \left(100[b_{50,s}(t)-b^\star(t)]\right)^2dt + J_{\mathrm{reg}}(s) $$

subject to:

$$ \max_t b_{90,s}(t) \le b_{\max} $$

and, only when terminal enforcement is active:

$$ b_{90,s}(T) \le b_T $$

The model's practical behavior follows from those equations:

- The target curve expresses what the user wants.
- The biology model determines how ethanol moves through the body.
- The Monte Carlo ensemble protects against overconfidence.
- The feasibility analysis explains which curves are physically plausible.
- The optimizer searches for the best available schedule within phase, drink,
  safety, and taper constraints.
