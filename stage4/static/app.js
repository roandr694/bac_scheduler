// BAC Planner - vanilla JS app shell

const MARGIN = { top: 28, right: 110, bottom: 42, left: 55 };
const SNAP_LEVELS = [0.02, 0.05, 0.08];
const SNAP_THRESHOLD = 0.004;

let CONFIG = null;
let STATE = null;
let BAC_MAX = 0.15;
let anchors = [];
let dragging = null;
let svgEl = null;
let terminalAnalysis = null;
let analysisTimer = null;
let analysisRequestId = 0;
let setupDirty = false;

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatBac(value) {
  if (value === null || value === undefined) return "none";
  return `${Number(value).toFixed(3)}%`;
}

function formatHours(value) {
  if (value === null || value === undefined) return "n/a";
  return `${Number(value).toFixed(2)}h`;
}

function fmtClock(t_hr) {
  const h = Math.floor(t_hr);
  let m = Math.round((t_hr - h) * 60);
  let hh = h;
  if (m === 60) {
    hh += 1;
    m = 0;
  }
  return `T+${String(hh).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

function setStateFromConfig(data) {
  CONFIG = data;
  STATE = {
    user: data.user,
    profiles: data.profiles || [],
    plans: data.plans || [],
    customDrinks: data.custom_drinks || [],
    activePlanId: data.active_plan_id,
    activeProfileId: data.active_profile_id,
    quality: data.quality || "standard",
    profile: clone(data.profile),
    phases: clone(data.phases || data.itinerary || []),
    constraints: clone(data.constraints),
    terminalGoal: data.terminal_goal || data.default_terminal_goal || "curve_only",
    tEndHr: data.t_end_hr,
    totalDurationHr: data.total_duration_hr,
    planName: activePlanName(data) || "Default Night",
  };
  anchors = clone(data.anchors || []);
  BAC_MAX = STATE.constraints.safety_ceiling;
  setupDirty = false;
}

function activePlanName(data = CONFIG) {
  const plan = (data.plans || []).find(p => p.id === data.active_plan_id);
  return plan ? plan.name : "";
}

function allDrinkOptions() {
  return [...(CONFIG.drinks || []), ...(STATE.customDrinks || []).map(d => ({ ...d, builtin: false }))];
}

function defaultDrinkMenu() {
  return allDrinkOptions().map(d => d.key);
}

function plannerPayload() {
  return {
    quality: STATE.quality,
    profile: STATE.profile,
    phases: STATE.phases,
    constraints: STATE.constraints,
    anchors,
    terminal_goal: STATE.terminalGoal,
  };
}

function updateDurations() {
  STATE.totalDurationHr = STATE.phases.reduce((sum, p) => sum + Number(p.duration || 0), 0);
  if (terminalAnalysis) {
    STATE.tEndHr = terminalAnalysis.effective_t_end_hr;
  } else {
    STATE.tEndHr = STATE.totalDurationHr + Number(STATE.constraints.passive_window_hr || 2);
  }
  CONFIG.total_duration_hr = STATE.totalDurationHr;
  CONFIG.t_end_hr = STATE.tEndHr;
  CONFIG.itinerary = STATE.phases;
}

function markSetupChanged() {
  setupDirty = true;
  terminalAnalysis = null;
  updateDurations();
  hideResults();
  renderAll();
  scheduleAnalysis();
}

function markCurveChanged() {
  hideResults();
  scheduleAnalysis();
}

// -----------------------------------------------------------------
// API
// -----------------------------------------------------------------
async function apiFetch(url, options = {}) {
  const opts = { ...options };
  opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
  }
  const r = await fetch(url, opts);
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

async function loadConfig() {
  const data = await apiFetch("/api/config");
  terminalAnalysis = null;
  hideResults();
  setStateFromConfig(data);
  renderAll();
  await requestAnalysis();
}

async function refreshConfigFromServer() {
  const data = await apiFetch("/api/config");
  terminalAnalysis = null;
  hideResults();
  setStateFromConfig(data);
  renderAll();
  await requestAnalysis();
}

// -----------------------------------------------------------------
// Setup panel rendering
// -----------------------------------------------------------------
function renderAll() {
  if (!CONFIG || !STATE) return;
  updateDurations();
  renderAccountPanel();
  renderPlanPanel();
  renderProfilePanel();
  renderPhasesPanel();
  renderDrinksPanel();
  renderConstraintsPanel();
  renderCurveStatus();
  renderAnalysisPanel();
  renderFeasibilityInfo();
  renderEditor();
}

function renderAccountPanel() {
  const el = document.getElementById("account-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  block.innerHTML = "<h3>Account</h3>";

  if (STATE.user) {
    block.innerHTML += `
      <div class="notice">Signed in as <b>${escapeHtml(STATE.user.username)}</b>. Plans, profiles, and custom drinks save locally.</div>
      <div class="button-row"><button id="logout-btn" class="btn-secondary">Log out</button></div>
    `;
    el.replaceChildren(block);
    document.getElementById("logout-btn").addEventListener("click", async () => {
      await apiFetch("/api/auth/logout", { method: "POST", body: {} });
      await refreshConfigFromServer();
    });
    return;
  }

  block.innerHTML += `
    <p class="panel-copy">Create a local account to save profiles, plans, and custom drinks on this machine.</p>
    <div class="field-grid">
      <div><label>Username</label><input id="auth-username" autocomplete="username"></div>
      <div><label>Password</label><input id="auth-password" type="password" autocomplete="current-password"></div>
    </div>
    <div class="button-row">
      <button id="login-btn" class="btn-secondary">Log in</button>
      <button id="register-btn" class="btn-primary">Create account</button>
    </div>
    <div id="auth-error" class="error"></div>
  `;
  el.replaceChildren(block);

  async function auth(action) {
    const username = document.getElementById("auth-username").value;
    const password = document.getElementById("auth-password").value;
    try {
      const data = await apiFetch(`/api/auth/${action}`, {
        method: "POST",
        body: { username, password },
      });
      setStateFromConfig(data);
      renderAll();
      await requestAnalysis();
    } catch (e) {
      document.getElementById("auth-error").textContent = e.message;
    }
  }
  document.getElementById("login-btn").addEventListener("click", () => auth("login"));
  document.getElementById("register-btn").addEventListener("click", () => auth("register"));
}

function renderPlanPanel() {
  const el = document.getElementById("plan-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  block.innerHTML = "<h3>Plans</h3>";

  if (!STATE.user) {
    block.innerHTML += `<p class="panel-copy">Log in to save and load multiple night plans.</p>`;
    el.replaceChildren(block);
    return;
  }

  const options = STATE.plans.map(p =>
    `<option value="${p.id}" ${p.id === STATE.activePlanId ? "selected" : ""}>${escapeHtml(p.name)}</option>`
  ).join("");
  block.innerHTML += `
    <div class="field-row">
      <div><label>Saved plans</label><select id="plan-select">${options}</select></div>
      <div><label>Plan name</label><input id="plan-name" value="${escapeHtml(STATE.planName)}"></div>
    </div>
    <div class="button-row">
      <button id="load-plan-btn" class="btn-secondary">Load</button>
      <button id="save-plan-btn" class="btn-primary">Save</button>
      <button id="save-as-plan-btn" class="btn-secondary">Save as new</button>
      <button id="new-plan-btn" class="btn-link">New unsaved plan</button>
    </div>
    <div id="plan-error" class="error"></div>
  `;
  el.replaceChildren(block);

  document.getElementById("plan-name").addEventListener("input", e => {
    STATE.planName = e.target.value;
  });
  document.getElementById("load-plan-btn").addEventListener("click", loadSelectedPlan);
  document.getElementById("save-plan-btn").addEventListener("click", () => savePlan(false));
  document.getElementById("save-as-plan-btn").addEventListener("click", () => savePlan(true));
  document.getElementById("new-plan-btn").addEventListener("click", () => {
    STATE.activePlanId = null;
    STATE.planName = "New Night";
    setupDirty = true;
    hideResults();
    renderAll();
  });
}

async function loadSelectedPlan() {
  const id = Number(document.getElementById("plan-select").value);
  if (!id) return;
  try {
    const data = await apiFetch(`/api/plans/${id}`);
    const plan = data.plan;
    const profile = STATE.profiles.find(p => p.id === plan.profile_id);
    STATE.activePlanId = plan.id;
    STATE.activeProfileId = plan.profile_id;
    STATE.planName = plan.name;
    STATE.profile = plan.profile || (profile ? profilePayloadFromRecord(profile) : clone(CONFIG.profile));
    STATE.quality = plan.quality || "standard";
    STATE.phases = clone(plan.phases);
    STATE.constraints = { ...STATE.constraints, ...plan.constraints };
    STATE.terminalGoal = plan.terminal_goal;
    BAC_MAX = STATE.constraints.safety_ceiling;
    anchors = clone(plan.anchors);
    setupDirty = false;
    terminalAnalysis = null;
    hideResults();
    renderAll();
    await requestAnalysis();
  } catch (e) {
    document.getElementById("plan-error").textContent = e.message;
  }
}

async function savePlan(saveAsNew) {
  const error = document.getElementById("plan-error");
  error.textContent = "";
  const name = document.getElementById("plan-name").value.trim() || "Saved Plan";
  const body = {
    name,
    profile_id: STATE.activeProfileId,
    ...plannerPayload(),
  };
  try {
    const endpoint = saveAsNew || !STATE.activePlanId ? "/api/plans" : `/api/plans/${STATE.activePlanId}`;
    const method = saveAsNew || !STATE.activePlanId ? "POST" : "PUT";
    const data = await apiFetch(endpoint, { method, body });
    STATE.activePlanId = data.plan.id;
    STATE.planName = data.plan.name;
    setupDirty = false;
    await refreshConfigFromServer();
  } catch (e) {
    error.textContent = e.message;
  }
}

function renderProfilePanel() {
  const el = document.getElementById("profile-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  const profileOptions = STATE.profiles.map(p =>
    `<option value="${p.id}" ${p.id === STATE.activeProfileId ? "selected" : ""}>${escapeHtml(p.name)}</option>`
  ).join("");
  block.innerHTML = `
    <h3>Profile</h3>
    ${STATE.user ? `<div class="field-row"><div><label>Saved profile</label><select id="profile-select">${profileOptions}</select></div><div><label>Profile name</label><input id="profile-name" value="${escapeHtml(activeProfileName())}"></div></div>` : `<p class="panel-copy">These settings can be saved after login.</p>`}
    <div class="field-grid">
      <div><label>Sex</label><select data-profile="sex">${enumOptions("sex", STATE.profile.sex)}</select></div>
      <div><label>Weight kg</label><input type="number" step="0.1" data-profile="weight_kg" value="${STATE.profile.weight_kg}"></div>
      <div><label>Height cm</label><input type="number" step="0.1" data-profile="height_cm" value="${STATE.profile.height_cm}"></div>
      <div><label>Age</label><input type="number" step="1" data-profile="age_years" value="${STATE.profile.age_years}"></div>
      <div><label>Tolerance</label><select data-profile="tolerance">${enumOptions("tolerance", STATE.profile.tolerance)}</select></div>
      <div><label>Meal size</label><select data-profile="meal_size">${enumOptions("meal_size", STATE.profile.meal_size)}</select></div>
      <div><label>Meal composition</label><select data-profile="meal_composition">${enumOptions("meal_composition", STATE.profile.meal_composition)}</select></div>
      <div><label>Hours since meal</label><input type="number" step="0.25" data-profile="hours_since_meal" value="${STATE.profile.hours_since_meal}"></div>
    </div>
    ${STATE.user ? `<div class="button-row"><button id="save-profile-btn" class="btn-secondary">Save profile</button><button id="save-profile-new-btn" class="btn-secondary">Save as new profile</button></div><div id="profile-error" class="error"></div>` : ""}
  `;
  el.replaceChildren(block);

  block.querySelectorAll("[data-profile]").forEach(input => {
    input.addEventListener("change", e => {
      const key = e.target.dataset.profile;
      STATE.profile[key] = e.target.type === "number" ? Number(e.target.value) : e.target.value;
      markSetupChanged();
    });
  });

  const profileSelect = document.getElementById("profile-select");
  if (profileSelect) {
    profileSelect.addEventListener("change", () => {
      const profile = STATE.profiles.find(p => p.id === Number(profileSelect.value));
      if (!profile) return;
      STATE.activeProfileId = profile.id;
      STATE.profile = profilePayloadFromRecord(profile);
      markSetupChanged();
    });
  }

  const saveBtn = document.getElementById("save-profile-btn");
  if (saveBtn) saveBtn.addEventListener("click", () => saveProfile(false));
  const saveNewBtn = document.getElementById("save-profile-new-btn");
  if (saveNewBtn) saveNewBtn.addEventListener("click", () => saveProfile(true));
}

function activeProfileName() {
  const profile = STATE.profiles.find(p => p.id === STATE.activeProfileId);
  return profile ? profile.name : "Profile";
}

function profilePayloadFromRecord(profile) {
  const { id, name, ...payload } = profile;
  return clone(payload);
}

function enumOptions(name, selected) {
  return (CONFIG.enums[name] || []).map(v =>
    `<option value="${escapeHtml(v)}" ${v === selected ? "selected" : ""}>${escapeHtml(v)}</option>`
  ).join("");
}

async function saveProfile(saveAsNew) {
  const error = document.getElementById("profile-error");
  if (error) error.textContent = "";
  const name = (document.getElementById("profile-name")?.value || "Profile").trim();
  try {
    const endpoint = saveAsNew || !STATE.activeProfileId ? "/api/profiles" : `/api/profiles/${STATE.activeProfileId}`;
    const method = saveAsNew || !STATE.activeProfileId ? "POST" : "PUT";
    const data = await apiFetch(endpoint, { method, body: { name, profile: STATE.profile } });
    STATE.activeProfileId = data.profile.id;
    const list = await apiFetch("/api/profiles");
    STATE.profiles = list.profiles || [];
    CONFIG.profiles = STATE.profiles;
    renderAll();
    await requestAnalysis();
  } catch (e) {
    if (error) error.textContent = e.message;
  }
}

function renderPhasesPanel() {
  const el = document.getElementById("phases-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  block.innerHTML = `
    <h3>Night phases</h3>
    <p class="panel-copy">Continuous phases allow flexible pours. Discrete phases schedule full servings. Zero phases block drinking.</p>
    <div id="phase-list"></div>
    <div class="button-row"><button id="add-phase-btn" class="btn-secondary">Add phase</button></div>
  `;
  el.replaceChildren(block);
  const list = document.getElementById("phase-list");
  STATE.phases.forEach((phase, idx) => list.appendChild(renderPhaseCard(phase, idx)));
  document.getElementById("add-phase-btn").addEventListener("click", () => {
    STATE.phases.push({
      name: `Phase ${STATE.phases.length + 1}`,
      duration: 1.0,
      mode: "continuous",
      style: null,
      menu: defaultDrinkMenu(),
    });
    markSetupChanged();
  });
}

function renderPhaseCard(phase, idx) {
  const card = document.createElement("div");
  card.className = "phase-card";
  card.innerHTML = `
    <div class="phase-head">
      <div class="phase-title">${idx + 1}. ${escapeHtml(phase.name || "Phase")}</div>
      <div class="phase-actions">
        <button data-action="up">Up</button>
        <button data-action="down">Down</button>
        <button data-action="delete">Delete</button>
      </div>
    </div>
    <div class="field-grid">
      <div><label>Name</label><input data-field="name" value="${escapeHtml(phase.name)}"></div>
      <div><label>Duration hr</label><input type="number" step="0.25" min="0.25" data-field="duration" value="${phase.duration}"></div>
      <div><label>Mode</label><select data-field="mode">${enumOptionsFromArray(CONFIG.enums.phase_modes, phase.mode)}</select></div>
      <div><label>Style</label><select data-field="style"><option value="">normal</option>${enumOptionsFromArray(CONFIG.enums.phase_styles, phase.style)}</select></div>
    </div>
    <div class="menu-checks">${phaseMenuCheckboxes(phase)}</div>
  `;
  card.querySelectorAll("[data-field]").forEach(input => {
    input.addEventListener("change", e => {
      const key = e.target.dataset.field;
      const value = e.target.type === "number" ? Number(e.target.value) : (e.target.value || null);
      phase[key] = value;
      if (key === "mode" && value === "zero") phase.menu = [];
      if (key === "mode" && value !== "zero" && !phase.menu.length) phase.menu = defaultDrinkMenu();
      markSetupChanged();
    });
  });
  card.querySelectorAll("[data-drink-ref]").forEach(input => {
    input.addEventListener("change", e => {
      const ref = e.target.dataset.drinkRef;
      const set = new Set(phase.menu || []);
      if (e.target.checked) set.add(ref);
      else set.delete(ref);
      phase.menu = Array.from(set);
      markSetupChanged();
    });
  });
  card.querySelectorAll("[data-action]").forEach(button => {
    button.addEventListener("click", () => {
      const action = button.dataset.action;
      if (action === "delete") STATE.phases.splice(idx, 1);
      if (action === "up" && idx > 0) [STATE.phases[idx - 1], STATE.phases[idx]] = [STATE.phases[idx], STATE.phases[idx - 1]];
      if (action === "down" && idx < STATE.phases.length - 1) [STATE.phases[idx + 1], STATE.phases[idx]] = [STATE.phases[idx], STATE.phases[idx + 1]];
      markSetupChanged();
    });
  });
  return card;
}

function enumOptionsFromArray(values, selected) {
  return (values || []).map(v =>
    `<option value="${escapeHtml(v)}" ${v === selected ? "selected" : ""}>${escapeHtml(v)}</option>`
  ).join("");
}

function phaseMenuCheckboxes(phase) {
  if (phase.mode === "zero") return `<span class="panel-copy">No drink menu for zero phases.</span>`;
  const selected = new Set(phase.menu || []);
  return allDrinkOptions().map(drink => `
    <label>
      <input type="checkbox" data-drink-ref="${escapeHtml(drink.key)}" ${selected.has(drink.key) ? "checked" : ""}>
      ${escapeHtml(drink.name)}
    </label>
  `).join("");
}

function renderDrinksPanel() {
  const el = document.getElementById("drinks-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  block.innerHTML = `
    <h3>Drinks</h3>
    <p class="panel-copy">Built-in drinks are always available. Custom drinks can be used in any drinking phase.</p>
    <div class="drink-list-compact">
      ${allDrinkOptions().map(d => `<div class="drink-pill">${escapeHtml(d.name)}<br>${Number(d.abv * 100).toFixed(1)}% ABV, ${Number(d.volume_ml).toFixed(0)} ml</div>`).join("")}
    </div>
  `;
  if (STATE.user) {
    block.innerHTML += `
      <div class="field-grid">
        <div><label>Name</label><input id="drink-name" value="Custom drink"></div>
        <div><label>ABV</label><input id="drink-abv" type="number" step="0.01" value="0.12"></div>
        <div><label>Volume ml</label><input id="drink-volume" type="number" step="1" value="150"></div>
        <div><label>Sip min</label><input id="drink-sip" type="number" step="1" value="30"></div>
        <div><label>Absorption h^-1</label><input id="drink-ka" type="number" step="0.1" value="2.5"></div>
        <div><label>Carbonation</label><input id="drink-carbonation" type="number" step="0.05" value="1.0"></div>
      </div>
      <div class="button-row"><button id="add-drink-btn" class="btn-secondary">Add custom drink</button></div>
      <div id="drink-error" class="error"></div>
    `;
  } else {
    block.innerHTML += `<p class="panel-copy">Log in to add custom drinks.</p>`;
  }
  el.replaceChildren(block);
  const addBtn = document.getElementById("add-drink-btn");
  if (addBtn) addBtn.addEventListener("click", addCustomDrink);
}

async function addCustomDrink() {
  const error = document.getElementById("drink-error");
  error.textContent = "";
  try {
    const data = await apiFetch("/api/drinks", {
      method: "POST",
      body: {
        name: document.getElementById("drink-name").value,
        abv: Number(document.getElementById("drink-abv").value),
        volume_ml: Number(document.getElementById("drink-volume").value),
        natural_sip_min: Number(document.getElementById("drink-sip").value),
        ka_base_hr: Number(document.getElementById("drink-ka").value),
        carbonation_factor: Number(document.getElementById("drink-carbonation").value),
      },
    });
    STATE.customDrinks.push(data.drink);
    CONFIG.custom_drinks = STATE.customDrinks;
    renderPhasesPanel();
    renderDrinksPanel();
  } catch (e) {
    error.textContent = e.message;
  }
}

function renderConstraintsPanel() {
  const el = document.getElementById("constraints-panel");
  const block = document.createElement("div");
  block.className = "panel-block";
  block.innerHTML = `
    <h3>Constraints</h3>
    <label>Calculation quality <select id="quality-select">${enumOptionsFromArray(["quick", "standard", "high"], STATE.quality)}</select></label>
    <p class="panel-copy">The safety ceiling is always enforced. Terminal goals are visible planning aids.</p>
    <div class="field-grid">
      <div><label>Safety ceiling BAC</label><input type="number" step="0.005" data-constraint="safety_ceiling" value="${STATE.constraints.safety_ceiling}"></div>
      <div><label>Passive window hr</label><input type="number" step="0.25" data-constraint="passive_window_hr" value="${STATE.constraints.passive_window_hr}"></div>
      <div><label>Max taper window hr</label><input type="number" step="0.25" data-constraint="max_terminal_window_hr" value="${STATE.constraints.max_terminal_window_hr}"></div>
    </div>
    <div class="terminal-goal-options" id="terminal-goal-options"></div>
  `;
  el.replaceChildren(block);
  block.querySelector("#quality-select").addEventListener("change", e => {
    STATE.quality = e.target.value;
    hideResults();
  });
  block.querySelectorAll("[data-constraint]").forEach(input => {
    input.addEventListener("change", e => {
      STATE.constraints[e.target.dataset.constraint] = Number(e.target.value);
      BAC_MAX = STATE.constraints.safety_ceiling;
      markSetupChanged();
    });
  });
  renderTerminalGoalOptions();
}

function renderTerminalGoalOptions() {
  const holder = document.getElementById("terminal-goal-options");
  if (!holder) return;
  holder.innerHTML = "";
  for (const goal of CONFIG.terminal_goals) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `terminal-goal-option${goal.key === STATE.terminalGoal ? " active" : ""}`;
    btn.setAttribute("aria-pressed", goal.key === STATE.terminalGoal ? "true" : "false");
    btn.innerHTML = `<span class="goal-title">${escapeHtml(goal.label)}</span><span class="goal-copy">${escapeHtml(goal.description)}</span>`;
    btn.addEventListener("click", () => {
      STATE.terminalGoal = goal.key;
      markSetupChanged();
    });
    holder.appendChild(btn);
  }
}

// -----------------------------------------------------------------
// Analysis and curve status
// -----------------------------------------------------------------
function scheduleAnalysis(delay = 250) {
  clearTimeout(analysisTimer);
  analysisTimer = setTimeout(() => requestAnalysis(), delay);
}

async function requestAnalysis() {
  if (!STATE || !anchors.length) return;
  const requestId = ++analysisRequestId;
  const panel = document.getElementById("terminal-analysis");
  panel.className = "analysis-panel busy";
  panel.textContent = "Analyzing the selected setup...";
  try {
    const analysis = await apiFetch("/api/analyze", {
      method: "POST",
      body: plannerPayload(),
    });
    if (requestId !== analysisRequestId) return;
    terminalAnalysis = analysis;
    STATE.tEndHr = analysis.effective_t_end_hr;
    updateDurations();
    renderAnalysisPanel();
    renderFeasibilityInfo();
    renderEditor();
  } catch (e) {
    if (requestId !== analysisRequestId) return;
    panel.className = "analysis-panel";
    panel.textContent = `Could not analyze the current setup: ${e.message}`;
  }
}

function renderCurveStatus() {
  const el = document.getElementById("curve-status");
  if (!setupDirty) {
    el.style.display = "none";
    el.textContent = "";
    return;
  }
  el.style.display = "block";
  el.innerHTML = `
    Setup changed. The existing curve is preserved, but phase boundaries or feasibility may have shifted.
    <button id="regen-inline-btn" class="btn-small">Regenerate curve</button>
  `;
  document.getElementById("regen-inline-btn").addEventListener("click", regenerateCurve);
}

function renderAnalysisPanel() {
  const panel = document.getElementById("terminal-analysis");
  panel.className = "analysis-panel";
  panel.innerHTML = "";
  if (!terminalAnalysis) {
    panel.textContent = "Configure the planner to see feasibility and taper guidance.";
    return;
  }

  const title = document.createElement("div");
  title.className = "analysis-title";
  title.textContent = `What this means: ${terminalAnalysis.terminal_goal_label}`;
  panel.appendChild(title);

  const desc = document.createElement("div");
  desc.textContent = terminalAnalysis.terminal_goal_analysis_text;
  panel.appendChild(desc);

  const horizon = document.createElement("div");
  horizon.className = "analysis-row";
  if (terminalAnalysis.terminal_target === null) {
    horizon.textContent = `No final BAC target is required. The plot shows ${formatHours(terminalAnalysis.terminal_window_hr)} after the active night so you can still see the modeled trend.`;
  } else {
    horizon.textContent = `Advisory target: ${formatBac(terminalAnalysis.terminal_target)} around ${fmtClock(terminalAnalysis.effective_t_end_hr)} (${formatHours(terminalAnalysis.terminal_window_hr)} after the active night). Estimated taper time from the current night-end curve: ${formatHours(terminalAnalysis.estimated_decay_hr)}.`;
  }
  panel.appendChild(horizon);

  const optimizeMode = document.createElement("div");
  optimizeMode.className = "analysis-row";
  optimizeMode.textContent = terminalAnalysis.terminal_target === null
    ? "When you optimize now, the optimizer matches the curve you drew."
    : (terminalAnalysis.terminal_enforced_if_optimized
      ? "When you optimize now, the curve already includes this taper, so the final goal will be enforced."
      : "When you optimize now, the optimizer still follows your drawn curve. Use the suggested curve if you want the final goal enforced.");
  panel.appendChild(optimizeMode);

  if (terminalAnalysis.warnings && terminalAnalysis.warnings.length) {
    const warnings = document.createElement("ul");
    warnings.className = "analysis-warnings";
    for (const w of terminalAnalysis.warnings) {
      const li = document.createElement("li");
      li.textContent = w;
      warnings.appendChild(li);
    }
    panel.appendChild(warnings);
  }

  if (terminalAnalysis.suggested_anchors) {
    const actions = document.createElement("div");
    actions.className = "analysis-actions";
    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = "btn-small";
    useBtn.textContent = "Use suggested curve";
    useBtn.addEventListener("click", () => {
      anchors = terminalAnalysis.suggested_anchors.map(a => ({ ...a }));
      setupDirty = false;
      hideResults();
      renderAll();
      requestAnalysis();
    });
    actions.appendChild(useBtn);
    const note = document.createElement("span");
    note.className = "suggested-note";
    note.textContent = "Gold dashed line shows the suggested taper.";
    actions.appendChild(note);
    panel.appendChild(actions);
  }
}

function renderFeasibilityInfo() {
  const info = document.getElementById("feasibility-info");
  if (!terminalAnalysis) {
    info.textContent = "";
    return;
  }
  const f = terminalAnalysis.feasibility;
  if (f.max_plateau === null) {
    info.innerHTML = `<strong>Curve-only mode:</strong> no final BAC target is being enforced. Current night-end target is <b>${formatBac(f.current_bac_at_active_end)}</b>; final shown target is <b>${formatBac(f.current_bac_at_effective_end)}</b>.`;
    return;
  }
  info.innerHTML = `<strong>Feasibility for selected goal:</strong> max sustainable plateau &asymp; <b>${formatBac(f.max_plateau)}</b> &nbsp;|&nbsp; max one-shot peak &asymp; <b>${formatBac(f.max_peak)}</b> &nbsp;|&nbsp; approx drinks budget: <b>${Number(f.drinks_budget).toFixed(1)} std drinks</b>`;
}

async function regenerateCurve() {
  try {
    const data = await apiFetch("/api/regenerate", {
      method: "POST",
      body: {
        quality: STATE.quality,
    profile: STATE.profile,
        phases: STATE.phases,
        constraints: STATE.constraints,
      },
    });
    anchors = clone(data.anchors);
    setupDirty = false;
    terminalAnalysis = null;
    hideResults();
    renderAll();
    await requestAnalysis();
  } catch (e) {
    alert(`Could not regenerate curve: ${e.message}`);
  }
}

// -----------------------------------------------------------------
// SVG coordinate and rendering
// -----------------------------------------------------------------
function getBounds(svg) {
  const vb = svg.viewBox.baseVal;
  return {
    w: vb.width,
    h: vb.height,
    plotX0: MARGIN.left,
    plotX1: vb.width - MARGIN.right,
    plotY0: MARGIN.top,
    plotY1: vb.height - MARGIN.bottom,
  };
}

function xOfT(svg, t) {
  const b = getBounds(svg);
  return b.plotX0 + (t / CONFIG.t_end_hr) * (b.plotX1 - b.plotX0);
}

function yOfBac(svg, bac) {
  const b = getBounds(svg);
  return b.plotY1 - (bac / BAC_MAX) * (b.plotY1 - b.plotY0);
}

function bacOfY(svg, y) {
  const b = getBounds(svg);
  return ((b.plotY1 - y) / (b.plotY1 - b.plotY0)) * BAC_MAX;
}

function clientToSvg(svg, event) {
  const pt = svg.createSVGPoint();
  pt.x = event.clientX;
  pt.y = event.clientY;
  const ctm = svg.getScreenCTM().inverse();
  return pt.matrixTransform(ctm);
}

function svgEl_(tag, attrs = {}, text = null) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== null) e.textContent = text;
  return e;
}

function clear(svg) {
  while (svg.firstChild) svg.removeChild(svg.firstChild);
}

function drawStaticBackground(svg) {
  let t = 0;
  for (const phase of STATE.phases) {
    const x0 = xOfT(svg, t);
    const x1 = xOfT(svg, t + Number(phase.duration));
    const b = getBounds(svg);
    svg.appendChild(svgEl_("rect", {
      x: x0,
      y: b.plotY0,
      width: x1 - x0,
      height: b.plotY1 - b.plotY0,
      class: `phase-bg-${phase.mode}`,
    }));
    const midX = (x0 + x1) / 2;
    svg.appendChild(svgEl_("text", {
      x: midX,
      y: b.plotY0 + 14,
      "text-anchor": "middle",
      class: "phase-label",
    }, phase.name));
    svg.appendChild(svgEl_("text", {
      x: midX,
      y: b.plotY0 + 28,
      "text-anchor": "middle",
      class: "phase-mode",
    }, `(${phase.mode})`));
    t += Number(phase.duration);
  }

  const activeEnd = STATE.totalDurationHr;
  const xActiveEnd = xOfT(svg, activeEnd);
  const xEnd = xOfT(svg, CONFIG.t_end_hr);
  const bb = getBounds(svg);
  svg.appendChild(svgEl_("rect", {
    x: xActiveEnd,
    y: bb.plotY0,
    width: Math.max(0, xEnd - xActiveEnd),
    height: bb.plotY1 - bb.plotY0,
    fill: "#f4f3ef",
    opacity: 0.5,
  }));

  const riskColors = { 0.02: "#1f7a3f", 0.05: "#7aa93f", 0.08: "#d89800", 0.15: "#c44a2a" };
  for (const rl of CONFIG.risk_lines) {
    const y = yOfBac(svg, rl.bac);
    const b = getBounds(svg);
    if (y < b.plotY0 || y > b.plotY1) continue;
    svg.appendChild(svgEl_("line", {
      x1: b.plotX0,
      y1: y,
      x2: b.plotX1,
      y2: y,
      stroke: riskColors[rl.bac] || "#888",
      class: "risk-line",
    }));
    svg.appendChild(svgEl_("text", {
      x: b.plotX1 + 6,
      y: y + 3,
      class: "risk-label",
      fill: riskColors[rl.bac] || "#888",
    }, `${formatBac(rl.bac)} ${rl.label}`));
  }

  const ceilY = yOfBac(svg, STATE.constraints.safety_ceiling);
  svg.appendChild(svgEl_("line", {
    x1: getBounds(svg).plotX0,
    y1: ceilY,
    x2: getBounds(svg).plotX1,
    y2: ceilY,
    class: "safety-ceiling",
  }));

  if (terminalAnalysis && terminalAnalysis.terminal_target !== null) {
    const termY = yOfBac(svg, terminalAnalysis.terminal_target);
    svg.appendChild(svgEl_("line", {
      x1: xActiveEnd,
      y1: termY,
      x2: xEnd,
      y2: termY,
      class: "terminal-target",
    }));
  }

  drawAxes(svg);
}

function drawAxes(svg) {
  const b = getBounds(svg);
  for (let v = 0; v <= BAC_MAX + 1e-6; v += 0.02) {
    const y = yOfBac(svg, v);
    svg.appendChild(svgEl_("line", { x1: b.plotX0 - 4, y1: y, x2: b.plotX0, y2: y, class: "axis-tick" }));
    svg.appendChild(svgEl_("text", { x: b.plotX0 - 7, y: y + 3, "text-anchor": "end", class: "axis-label" }, v.toFixed(2)));
  }
  svg.appendChild(svgEl_("text", {
    x: 12,
    y: (b.plotY0 + b.plotY1) / 2,
    "text-anchor": "middle",
    class: "axis-label",
    transform: `rotate(-90, 12, ${(b.plotY0 + b.plotY1) / 2})`,
  }, "BAC (%)"));

  for (let t = 0; t <= CONFIG.t_end_hr + 1e-6; t += 1.0) drawTimeTick(svg, t);
  if (Math.abs(CONFIG.t_end_hr - Math.round(CONFIG.t_end_hr)) > 0.02) drawTimeTick(svg, CONFIG.t_end_hr);
  svg.appendChild(svgEl_("text", { x: (b.plotX0 + b.plotX1) / 2, y: b.plotY1 + 36, "text-anchor": "middle", class: "axis-label" }, "Hours from start"));
}

function drawTimeTick(svg, t) {
  const b = getBounds(svg);
  const x = xOfT(svg, t);
  svg.appendChild(svgEl_("line", { x1: x, y1: b.plotY1, x2: x, y2: b.plotY1 + 4, class: "axis-tick" }));
  svg.appendChild(svgEl_("text", { x, y: b.plotY1 + 18, "text-anchor": "middle", class: "axis-label" }, `${Number(t).toFixed(t % 1 === 0 ? 0 : 1)}h`));
}

function polylinePoints(svg, pts) {
  return [...pts]
    .sort((a, b) => a.t - b.t)
    .map(a => `${xOfT(svg, a.t)},${yOfBac(svg, a.bac)}`)
    .join(" ");
}

function renderEditor() {
  if (!STATE || !svgEl) return;
  clear(svgEl);
  drawStaticBackground(svgEl);

  if (terminalAnalysis && terminalAnalysis.suggested_anchors) {
    svgEl.appendChild(svgEl_("polyline", {
      points: polylinePoints(svgEl, terminalAnalysis.suggested_anchors),
      class: "suggested-line",
    }));
  }
  svgEl.appendChild(svgEl_("polyline", { points: polylinePoints(svgEl, anchors), class: "target-line editor" }));

  if (dragging) {
    for (const lev of SNAP_LEVELS) {
      if (Math.abs(dragging.bac - lev) < SNAP_THRESHOLD) {
        const y = yOfBac(svgEl, lev);
        const b = getBounds(svgEl);
        svgEl.appendChild(svgEl_("line", {
          x1: b.plotX0,
          y1: y,
          x2: b.plotX1,
          y2: y,
          stroke: "#c44a2a",
          "stroke-width": 1.5,
          "stroke-dasharray": "2 3",
          opacity: 0.5,
        }));
      }
    }
  }

  for (const a of anchors) {
    const cx = xOfT(svgEl, a.t);
    const cy = yOfBac(svgEl, a.bac);
    const isSnap = SNAP_LEVELS.some(l => Math.abs(a.bac - l) < 1e-4);
    const circle = svgEl_("circle", {
      cx,
      cy,
      r: 7,
      class: `anchor${a === dragging ? " dragging" : ""}${isSnap ? " snap-hit" : ""}`,
    });
    circle.addEventListener("mousedown", e => startDrag(e, a));
    circle.addEventListener("touchstart", e => startDrag(e, a), { passive: false });
    svgEl.appendChild(circle);
    svgEl.appendChild(svgEl_("text", { x: cx, y: cy - 12, "text-anchor": "middle", class: "anchor-value" }, formatBac(a.bac)));
  }
}

function startDrag(e, anchor) {
  e.preventDefault();
  dragging = anchor;
  renderEditor();
  document.addEventListener("mousemove", onDragMove);
  document.addEventListener("mouseup", endDrag);
  document.addEventListener("touchmove", onDragMove, { passive: false });
  document.addEventListener("touchend", endDrag);
}

function onDragMove(e) {
  if (!dragging) return;
  e.preventDefault();
  const ev = e.touches ? e.touches[0] : e;
  const pt = clientToSvg(svgEl, ev);
  let newBac = Math.max(0, Math.min(BAC_MAX, bacOfY(svgEl, pt.y)));
  for (const lev of SNAP_LEVELS) {
    if (Math.abs(newBac - lev) < SNAP_THRESHOLD) {
      newBac = lev;
      break;
    }
  }
  dragging.bac = Math.min(BAC_MAX, newBac);
  renderEditor();
}

function endDrag() {
  dragging = null;
  document.removeEventListener("mousemove", onDragMove);
  document.removeEventListener("mouseup", endDrag);
  document.removeEventListener("touchmove", onDragMove);
  document.removeEventListener("touchend", endDrag);
  renderEditor();
  markCurveChanged();
}

// -----------------------------------------------------------------
// Results
// -----------------------------------------------------------------
function renderResultPlot(trajectory, target, schedule) {
  const svg = document.getElementById("result-plot");
  clear(svg);
  drawStaticBackground(svg);

  const b = getBounds(svg);
  const t = trajectory.t;
  const p10 = trajectory.bac_p10;
  const p90 = trajectory.bac_p90;
  const p50 = trajectory.bac_p50;
  const bandPts = [];
  for (let i = 0; i < t.length; i++) bandPts.push(`${xOfT(svg, t[i])},${yOfBac(svg, p10[i])}`);
  for (let i = t.length - 1; i >= 0; i--) bandPts.push(`${xOfT(svg, t[i])},${yOfBac(svg, p90[i])}`);
  svg.appendChild(svgEl_("polygon", { points: bandPts.join(" "), class: "result-band" }));

  const medPts = t.map((ti, i) => `${xOfT(svg, ti)},${yOfBac(svg, p50[i])}`);
  svg.appendChild(svgEl_("polyline", { points: medPts.join(" "), class: "result-median" }));

  const tgPts = target.t.map((ti, i) => `${xOfT(svg, ti)},${yOfBac(svg, target.bac[i])}`);
  svg.appendChild(svgEl_("polyline", { points: tgPts.join(" "), class: "target-line result" }));

  for (const ev of schedule) {
    const x = xOfT(svg, ev.t_start);
    svg.appendChild(svgEl_("line", { x1: x, y1: b.plotY0, x2: x, y2: b.plotY1, class: "drink-marker" }));
  }
}

function renderDiagnostics(d) {
  const div = document.getElementById("diagnostics");
  div.innerHTML = "";
  const cards = [
    { label: "Drinks", value: d.n_drinks, cls: "" },
    { label: "Std drinks", value: Number(d.total_std_drinks).toFixed(1), cls: "" },
    { label: "Peak BAC (p90)", value: formatBac(d.p_peak), cls: d.safety_ok_peak ? "ok" : "warn" },
    { label: "Final BAC (p90)", value: formatBac(d.p_final), cls: d.terminal_goal_met === null ? "" : (d.terminal_goal_met ? "ok" : "warn") },
    { label: "Tracking error", value: Number(d.tracking_err).toFixed(1), cls: "" },
  ];
  if (d.terminal_target !== null) {
    cards.push({ label: d.terminal_enforced ? "Terminal goal" : "Advisory goal", value: formatBac(d.terminal_target), cls: d.terminal_goal_met ? "ok" : "" });
  }
  for (const c of cards) {
    const card = document.createElement("div");
    card.className = `diag-card ${c.cls}`;
    card.innerHTML = `<div class="label">${escapeHtml(c.label)}</div><div class="value">${escapeHtml(c.value)}</div>`;
    div.appendChild(card);
  }
}

function renderDrinkList(events) {
  const ol = document.getElementById("drink-list");
  ol.innerHTML = "";
  if (!events.length) {
    const li = document.createElement("li");
    li.textContent = "No drinks scheduled.";
    ol.appendChild(li);
    return;
  }
  for (const ev of events) {
    const li = document.createElement("li");
    const clock = document.createElement("span");
    clock.className = "clock";
    clock.textContent = fmtClock(ev.t_start);
    li.appendChild(clock);
    li.appendChild(document.createTextNode(` ${ev.description}`));
    ol.appendChild(li);
  }
}

function hideResults() {
  document.getElementById("results-section").style.display = "none";
}

async function optimize() {
  const loading = document.getElementById("loading");
  loading.style.display = "flex";
  const btn = document.getElementById("optimize-btn");
  btn.disabled = true;
  try {
    const result = await apiFetch("/api/optimize", { method: "POST", body: plannerPayload() });
    terminalAnalysis = result.terminal_analysis;
    STATE.tEndHr = terminalAnalysis.effective_t_end_hr;
    updateDurations();
    renderAnalysisPanel();
    renderFeasibilityInfo();
    renderResultPlot(result.trajectory, result.target, result.schedule);
    renderDiagnostics(result.diagnostics);
    renderDrinkList(result.schedule);
    document.getElementById("results-section").style.display = "block";
    document.getElementById("results-section").scrollIntoView({ behavior: "smooth" });
  } catch (e) {
    alert(`Error: ${e.message}`);
  } finally {
    loading.style.display = "none";
    btn.disabled = false;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  svgEl = document.getElementById("editor");
  document.getElementById("optimize-btn").addEventListener("click", optimize);
  document.getElementById("regenerate-btn").addEventListener("click", regenerateCurve);
  loadConfig();
});
