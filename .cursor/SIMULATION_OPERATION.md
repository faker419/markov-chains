# Simulation Operation: What the Code Actually Does

This document describes the simulation based on the code (not the README). At the end, it compares with the documentation and notes gaps or bugs.

**Applied fixes (from comparison section):** main.py no longer uses `demand_per_day` (demand from ComponentDemand; CLI uses `--config-id`). The simulation engine is event-driven only; total_production counts only non-intermediate components. README updated (temperature °C, alpha note, BOM→process flows, demand wording). **Zero production root cause:** If demanded components have **no ComponentProcess** rows, the sim has no process flows → no mould assignment from process flows → no production credited. Fix: run `create_missing_process_flows.py` to backfill INJECTION_STRETCH process flows, or re-seed (seed now creates them). Use `trace_simulation.py --config-id N` to inspect.

---

## 1. Entry point and flow

**From the app (Streamlit):**
- User selects components and sets “Quantity to Produce” per component, plus **Simulation Days**, **Monte Carlo Runs**, and **Alpha**.
- On “Run Simulation”:
  1. A new `SimulationConfig` is created (name, `alpha`, `simulation_days`, `monte_carlo_runs`). No “demand per day” is stored on the config.
  2. For each selected component, a `ComponentDemand` row is saved: `config_id`, `component_id`, `demand` (the quantity to produce over the whole horizon).
  3. `MonteCarloRunner(session, config, warm_start=...)` is created and `runner.run(save_results=True)` is called.

**From the CLI (`main.py`):**
- Demand is per component in `ComponentDemand` (not per day). CLI uses `--config-id` to run an existing config; no `demand_per_day` on config.

**Monte Carlo runner (`monte_carlo.py`):**
- Builds **event-driven** simulation only: `EventDrivenSimulation(session, config, warm_start=True)` (or `warm_start=False` for cold start).
- Runs `config.monte_carlo_runs` independent runs, each calling `self.simulation.run()`, saves each as `SimulationResult` if `save_results=True`, then `PurchaseAnalyzer.analyze_purchases(results, percentile=10.0)`.
- **Progress:** Prints progress every 5/10/25/50/100 runs (depending on total) with elapsed time and ETA; supports optional `progress_callback(run_num, total, elapsed_sec)` for UI (e.g. Streamlit progress bar).

---

## 2. Data used (inputs)

**From the database:**

| Data | Source | Use |
|------|--------|-----|
| **Machines** | `Machine` | One in-memory `Machine` (from `machine.py`) per DB row: id, name, machine_type, cycle_time_seconds, electronic_wait_minutes, requires_heating, preheat_target_temp, heat_rate, decay_rate. |
| **Mould assignment** | `MouldAssignment` (is_active=True) → which mould is on which machine; overridden by process-flow assignment for demanded components. |
| **Moulds** | `Mould` | Cavitation and compatibility; assignment from `MouldAssignment` and process-flow assignment. |
| **Component demands** | `ComponentDemand` for `config_id` | Map component_id → demand (total quantity to produce over the full horizon). |
| **Process flows** | `ComponentProcess` for each demanded component_id | Process type (DIRECT_BLOW, DIRECT_INJECTION, INJECTION_STRETCH) and which moulds (injection, stretch, blow); used to know who produces/consumes what and for process-flow mould assignment. |
| **Components** | `Component` | For intermediates: `initial_stock` seeds WIP buffers; `is_intermediate` drives buffer logic. For finals: name used in inventory and in demand comparison. |
| **Power** | `DowntimeEvent` | Used by `PowerEventGenerator` for average outage duration when present; failure probability and duration bounds from UI/config. |

**Variables set at run time:**

- **Config:** `config.simulation_days`, `config.monte_carlo_runs`.
- **Horizon:** `config.simulation_days * 24 * 60` minutes.
- **Warm start:** event-driven uses `warm_start=True` by default (machines start at `preheat_target_temp`; if False, start at 0 °C).

**Power parameters:** From UI expander or defaults (probability_of_failure, default_outage_duration_minutes, outage_duration_variation_min/max, outage_duration_min_minutes). It is **only used** when the generator falls back to **ProductionHistory** (i.e. when there are **no** `DowntimeEvent` rows). In that path, α weights “recent” (last 30 days) vs “all” history for failure probability and average outage duration. When **only** `DowntimeEvent` data exists, failure probability is fixed at 0.01 and **alpha has no effect**. So the UI/config still expose alpha for the ProductionHistory path; with DowntimeEvent-only data, changing alpha does nothing.

**BOM / “Knowledge extraction”:** There is **no** BOM table or “knowledge extraction” feature in the codebase. Routing is entirely **ComponentProcess** (process type + injection/stretch/blow moulds). Old BOM handling was removed (see `data_management.py` comment and `database.py` drops). Docs that mention “BOM” should say “component process flows” instead.

---

## 3. Power (Markov-style) and outage duration

**`PowerEventGenerator` (in `simulation.py`; used by event-driven engine):**

- **Factory-wide:** One draw per 10‑minute check; when power fails, all machines go DOWN together.
- **Data:** Uses **DowntimeEvent** only. If rows exist: `average_outage_duration` = mean of `duration_minutes`; else uses UI/default `default_outage_duration_minutes`. `probability_of_failure` and duration bounds come from UI (power_params) or defaults.
- **Per check:** `should_power_fail()` → `random.random() < probability_of_failure`.
- **Duration:** `get_outage_duration()` → `max(min_minutes, average_outage_duration * uniform(variation_min, variation_max))`; min and variation range from UI or defaults.

There is no ProductionHistory or alpha; power model is DowntimeEvent + configurable parameters.

---

## 4. How the engine advances time and produces

### Event-driven (`simulation_event_driven.py`)

- **Time:** `current_time` in minutes; horizon = `config.simulation_days * 24 * 60`.
- **Events:** Priority queue (heapq). Types: POWER_CUT_START (periodic every 10 min), POWER_RESTORED, REBOOT_COMPLETE, PREHEAT_COMPLETE, CHANGEOVER_START/END. **BUFFER_CHECK** is no longer used for rescheduling (was causing millions of events); idle stretchers are woken in the same event when producers add to the buffer.
- **Power:** Every 10 minutes a POWER_CUT_START with `is_check=True` fires; then `should_power_fail()`; if true, power off and schedule POWER_RESTORED at `current_time + duration`. So event count per run is ~(horizon_minutes / 10) plus power-restore/reboot/preheat events (tens of thousands, not millions).
- **Processing an event:** `elapsed_minutes = event.timestamp - current_time`. Update all machine states over `elapsed_minutes`; then production only for RUNNING machines, credited only when it contributes to demanded components (injectors/blow only if `_get_produced_component_for_machine` returns a component; stretchers in a separate block with `can_produce`). After producer output is added to the buffer, **idle stretchers are woken** (state → RUNNING) if their required component now has stock. Then stretchers consume from WIP and add to final component inventory. Then `current_time = event.timestamp` and event-specific logic.
- **Mould assignment:** From **MouldAssignment** (is_active), then **overridden by process-flow assignment** for demanded components. If **MouldInventory** is empty or a mould is not listed, process-flow assignment treats availability as 1 so assignment can occur.
- **Performance:** `_component_by_id` and `_mould_by_id` caches are built once (in `__init__`); all Component/Mould lookups in the event loop use these caches to avoid DB queries and keep runs fast.

---

## 5. Machine state and production formula

**Machine Performance (Results):** Only production that contributes to demanded components is credited to each machine’s `total_production`. So only injectors with a mould that matches a demanded process (e.g. IM1/IM10 for preforms) and stretchers that actually produce a demanded final component show non-zero production; blow machines show 0 when there are no direct-blow components in demand.

**States:** RUNNING, DOWN, REBOOTING, HEATING, IDLE_WAITING_FOR_MATERIAL.

- **Power off:** All go DOWN; thermal machines lose temperature at `decay_rate` (°C/min).
- **Power on from DOWN:** If electronic reboot and/or thermal recovery are needed, machine goes to REBOOTING (or HEATING only if no reboot). **Reboot and heating run concurrently:** both timers advance in the same state; the machine returns to RUNNING only when **both** electronic wait and preheat are complete. Whichever is longer is the effective bottleneck.
- **REBOOTING:** Electronic timer counts down and temperature increases (if `requires_heating`) in parallel. Transition to RUNNING when both `electronic_reboot_timer >= electronic_wait_minutes` and `current_temp >= preheat_target_temp` (or no heating required).
- **HEATING:** Used when no reboot is needed (e.g. cold start with `electronic_wait_minutes == 0`). Increase `current_temp` by `heat_rate * elapsed` until ≥ `preheat_target_temp`, then RUNNING.
- **RUNNING:** Production = (60 / cycle_time_seconds) × cavitation × time_minutes.
- **STRETCHER only:** If WIP for required preform is empty → IDLE_WAITING_FOR_MATERIAL; when material appears (and power on), back to RUNNING.

**Thermal model in code:** Temperature is in °C (`current_temp`, `preheat_target_temp`), not “percentage 0–1”. README’s “temperature percentage (0.0 to 1.0)” is outdated.

---

## 6. WIP buffers and “production” vs “demand”

- **Intermediates:** `Component.initial_stock` seeds `component_inventory[component.name]` at start. Producers (injectors for preforms, blow for direct) add to that key; stretchers consume from it and add to the **final** component’s key in `component_inventory`.
- **Demand:** `total_demand = sum(component_demands.values())` over all components that have a row in `ComponentDemand` for this config.
- **Total production:** Only **non-intermediate** demanded components count:  
  `total_production += inventory` only when `not component.is_intermediate`.

**demand_met:** `total_production >= total_demand`.

**Preform / INJECTION_STRETCH (does the sim produce preform first?):** You set demand only for the **final** component (e.g. bottle), not for the preform. The simulation does **not** compute a target preform quantity from bottle demand. It does correctly model **injector → buffer → stretcher**: the injector produces the preform into `component_inventory[preform_name]`, and the stretcher consumes from that buffer and adds to the final component. Both run in parallel each step (no separate “phase 1: preforms, then phase 2: stretch”). The needed preform quantity is implicit (1 preform → 1 bottle); if the injector can’t keep up, the buffer runs low and the stretcher sees material starvation. Set `Component.initial_stock` on the preform so the buffer has stock at day 0.

---

## 7. What gets saved and analyzed

- **Per run:** `SimulationResult`: config_id, run_number, total_production, total_downtime_minutes, electronic_wait_minutes, thermal_wait_minutes, material_starvation_minutes, demand_met.
- **Analyzer:** Takes the list of result dicts; P10 production = `np.percentile(total_productions, 10)`; demand = `total_demands[0]`. If P10 ≥ demand → success, no recommendations. Else: averages of electronic/thermal/material_starvation and downtime; then recommendations (WIP_BUFFER, reduce electronic wait, MACHINE, MOULD, CAPACITY) based on which wait dominates and machine stats (efficiency, types).

---

## 8. Documentation vs script: gaps and fixes

| Topic | README / docs | What the script does | Gap / action |
|-------|----------------|----------------------|--------------|
| **Time step / engine** | “10-minute intervals”, “51,840 steps” | Default is **event-driven**; no fixed 10-min steps. Event-driven only; variable time steps (power checks every 10 min, reboot/preheat events). | Doc should state event-driven and variable time steps. |
| **Simulation days** | “360 days”, “360-day production run” | **config.simulation_days** → horizon = simulation_days × 24 × 60 minutes (continuous; no operating-window or holiday modelling). | Doc can say “configurable via Simulation Days” for both. |
| **Temperature** | “Temperature percentage (0.0 to 1.0)” | Model uses **°C** (preheat_target_temp, current_temp, heat_rate, decay_rate). | Update doc to “temperature in °C”. |
| *(removed: alpha)* | “α = 1.0: last 30 days; α = 0.0: full history” | Only used when **ProductionHistory** is used. When only **DowntimeEvent** exists, probability is fixed 0.01 and alpha is not used. | Doc should say alpha only affects probability when using ProductionHistory; with DowntimeEvent-only, probability is default. |
| **Power probability** | “Markov Chain probability” | Single per-check probability + random duration; no Markov matrix. With DowntimeEvent, probability is hardcoded 0.01. | Doc could say “probability per check” and note that with DowntimeEvent the rate is not yet inferred from event timing. |
| **Demand** | README example “Demand per Day: 10,000” | Demand is **per component** for the **whole horizon** in `ComponentDemand`, not “per day” on config. | Align README/main example with “quantity to produce (total over simulation days)” and fix main.py demand_per_day bug. |
| **BOM / “Knowledge extraction”** | “BOM relationships” | No BOM table in models; routing is **ComponentProcess** (process type + injection/stretch/blow moulds). | Replace “BOM” with “component process flows” in doc. |
| **Total production** | — | Only **non-intermediate** demanded components’ inventory counts toward total_production. | Fixed. |

---

## 9. Summary

- **Entry:** Streamlit creates `SimulationConfig` + `ComponentDemand` rows, then `MonteCarloRunner` (event-driven only).
- **Data:** Machines, moulds (assignment from `MouldAssignment` and process-flow assignment), `ComponentDemand` and `ComponentProcess` for demanded components, `Component.initial_stock` for WIP, and DowntimeEvent for power (average outage duration); failure probability and bounds from UI.
- **Power:** One factory-wide failure probability per 10-minute check (from UI); duration from DowntimeEvent average or default, with UI-configurable variation and minimum.
- **Production:** RUNNING machines produce at (60/cycle_time_seconds)*cavitation per minute; producers fill WIP, stretchers drain WIP and fill final component inventory.
- **Result:** total_production vs total_demand → demand_met; only non-intermediate production counts. Analyzer uses P10 production and average waits to suggest WIP buffer, electronic/thermal/mould/machine recommendations.

**Helper scripts:** `inspect_last_run.py` (print last config’s results and diagnostics), `trace_simulation.py --config-id N` (inspect demanded components, process flows, mould assignment, process-flow assignment), `create_missing_process_flows.py` (backfill INJECTION_STRETCH ComponentProcess for stretch bottles). **Seed:** `seed_from_mermaid.py` now creates `ComponentProcess` for INJECTION_STRETCH (final components with “from Xg” in name and matching preform).

---

## 10. Reality vs code: operating schedule, shift change, thermal

**Operating schedule (reality):** Production runs 24h from **Monday 7:00** to **Saturday 12:00**, excluding major holidays (e.g. Christmas, Easter, New Year). So the effective week is ~5.5 days of continuous running, with no production during weekends and holidays.

**Code today:** The simulation uses a **continuous** horizon of `simulation_days * 24 * 60` minutes. There is **no** modelling of:
- A Monday–Saturday window or weekend/holiday exclusion
- Any calendar; time is "minutes from t=0" only

So "simulation days" is a total minute budget, not "working days" in the real schedule sense.

**Shift change and daily cold start (reality):** For **some** machinery that requires heating, even though the line runs 24h, a **shift change** occurs every day. Those machines are treated as going to ambient once per day and therefore require **one heating-from-ambient (cold start) per day** in addition to any power-outage recovery.

**Code today:** There is **no** daily cold start or shift-change event. Thermal machines either start warm (`warm_start=True`) or cold once at t=0 (`warm_start=False`). Heat loss and recovery are only applied on **power outage**: when power is off, temperature decays at `decay_rate` (°C/min); when power returns, temperature rises at `heat_rate` (°C/min) until `preheat_target_temp`. So outage-driven thermal behaviour is in the code; daily cold start due to shift change is not.

**Reboot vs heating (reality and code):** After power returns, electronic restart and preheating happen **concurrently**; which of them is longer determines the bottleneck. The code matches this: in both the machine step logic and the event-driven `_update_machine_state`, reboot timer and temperature advance in parallel in REBOOTING, and the machine goes RUNNING only when both are complete.

**When is ProductionHistory in use?** The power model uses **ProductionHistory** only when there are **no** `DowntimeEvent` rows in the DB. If **any** DowntimeEvent exists, the code uses DowntimeEvent for average outage duration and ignores ProductionHistory; **alpha is then unused** and failure probability comes from the config/UI “Power & stochastic parameters” (default 0.01). So if you run with no Production History data and/or with DowntimeEvent data, alpha has no effect; the UI makes this clear and exposes the probability/outage knobs in the expander.

**BOM:** BOM was already removed from this codebase earlier (replaced by ComponentProcess). There is no BOM table or feature; routing is entirely ComponentProcess. Nothing was removed in the recent doc updates.

**Operating schedule: manual vs calendar.** The sim does not model a weekly window (e.g. Mon 7am–Sat 12pm) or holidays. You can either: **(A)** Manually compute effective working minutes (e.g. 5.5 days × 24 h × 60 × 52 weeks minus holidays) and set **Simulation Days** so that `simulation_days * 24 * 60` equals that minute budget; or **(B)** Add a future feature: calendar + operating window so the engine only advances production during “on” periods. (A) requires no code change; (B) would need a timeline/calendar and logic to skip or scale time outside the window.

**Calendar + operating window (difficulty).** Adding a run calendar for the upcoming year (when production started/stopped, electricity details, etc.) is **moderate to high** effort. You need: (1) A **calendar/timeline**: start date + operating schedule (e.g. Mon 7:00–Sat 12:00, exclude holidays); the engine maps simulation minutes to calendar time and only runs during on-windows; events get calendar timestamps. (2) A **year view**: record per run when the sim was producing vs idle (power off, holiday, outside hours); export or UI (e.g. Gantt or calendar heatmap) showing start/stop and power-on vs power-off segments. That implies logging state changes with calendar time during the sim or post-processing events with a calendar. **Implementation scope:** Operating window only ~1–2 days; calendar + event log ~2–4 days; year-view UI/export ~1–2 days. **Rough total: about one to two weeks** for calendar + operating window + year view with electricity details, with tests.
