# Plan: Calendar, Timeline, Logs, and Year View (Run Calendar)

This document is a task plan to fully integrate:
1. **Calendar + operating window** – simulation runs only during configured working times (e.g. Mon 7:00–Sat 12:00) with holiday exclusion.
2. **Timeline** – simulation time mapped to calendar datetime; events carry real dates/times.
3. **Logs** – structured record of production on/off, power on/off, and key events over time (for analysis and display).
4. **Year view** – a “calendar of the run” for the upcoming year: when production started/stopped, electricity details, and optionally machine-level state.

---

## Current state

- Simulation uses a **continuous** horizon: `simulation_days * 24 * 60` minutes from t=0.
- No notion of week, weekend, or holidays; no calendar dates.
- No persistent event log; results are aggregated (total_production, total_downtime_minutes, etc.) per run.

---

## Phase 1: Operating window (engine only)

**Goal:** Simulation clock advances only during “on” periods. Horizon becomes “effective working minutes.”

**Tasks:**

1. **Define schedule model**
   - Add config for: start_date (date), operating pattern (e.g. “Mon 7:00 – Sat 12:00” or hours per week), and list of holiday dates (or a rule set).
   - Store in DB or in simulation config (e.g. new table `operating_schedule` or JSON on `SimulationConfig`).

2. **Implement “effective time” in event-driven engine**
   - Given a simulation minute `t`, compute whether we’re inside an “on” window and how many “on” minutes have elapsed so far.
   - Option A: Precompute a list of (sim_minute_start, sim_minute_end) for each continuous “on” segment over the horizon; event loop only advances through those segments.
   - Option B: At each event, map simulation minute to calendar datetime; if outside window, skip to next window start (or next event in next window).
   - Ensure power-check events, production credit, and machine state updates only occur during on-windows.

3. **Tests**
   - Unit tests: given a simple schedule (e.g. 8h/day, no holidays), total “on” minutes over N days matches expected.
   - One full run: horizon = 1 week with Mon–Sat 7:00–12:00; verify no production outside window.

**Deliverable:** Running a simulation with an operating schedule uses only effective working minutes; results are comparable to “manual” calculation of working minutes today.

---

## Phase 2: Calendar timeline and event timestamps

**Goal:** Every simulation event has a calendar datetime (start_date + mapping from simulation minute to “on” segment).

**Tasks:**

1. **Timestamp helper**
   - Function: `sim_minute_to_calendar_datetime(sim_minute, start_date, schedule)` → datetime (or None if outside window).
   - Used when enqueueing or processing events so each event can carry `calendar_time`.

2. **Attach calendar time to events**
   - Extend `SimulationEvent` (or event payload) with optional `calendar_datetime`.
   - When events are pushed/processed, set `calendar_datetime` from current simulation minute and schedule.

3. **Optional: persist event stream**
   - Either in-memory list for the run (e.g. list of dicts: `{sim_minute, calendar_datetime, event_type, machine_id?, power_on?, ...}`) or write to DB/CSV during run.
   - Enables Phase 3 and 4 without re-running.

**Deliverable:** Simulation runs with a start date and schedule; events have calendar timestamps; optional event list for the run.

---

## Phase 3: Event and state logs

**Goal:** Structured logs for “when was production on/off”, “when was power on/off”, and key state changes (e.g. machine RUNNING → DOWN).

**Tasks:**

1. **Define log schema**
   - **Power log:** (calendar_datetime, duration_minutes, power_on: bool) for each power-change segment.
   - **Production log:** (calendar_datetime, duration_minutes, producing: bool) per machine or factory-level.
   - **State change log:** (calendar_datetime, machine_id, from_state, to_state) for RUNNING/DOWN/REBOOTING/HEATING/IDLE_WAITING_FOR_MATERIAL.
   - Decide: in-memory for one run, or DB table(s) for persistence across runs.

2. **Instrument event-driven engine**
   - On power on/off: append to power log.
   - On production start/stop (machine enters/leaves RUNNING): append to production log and/or state change log.
   - Use calendar_datetime from Phase 2.

3. **Export**
   - CSV or JSON export of power log and production (and optionally state) for a given run, for use in year view or external tools.

**Deliverable:** Each run can produce power log and production/state logs with calendar timestamps; exportable.

---

## Phase 4: Year view (calendar of the run)

**Goal:** A view of the run over the upcoming year: when production started/stopped, electricity details, and optionally machine-level state (e.g. Gantt or calendar heatmap).

**Tasks:**

1. **Data source**
   - Consume the event log / state log from Phase 3 (either from persisted store or from in-memory run result).
   - Aggregate to daily or weekly intervals if needed (e.g. “hours producing per day”, “power-off count per day”).

2. **UI or export**
   - **Option A – Streamlit page:** New page “Run calendar” or “Year view”: select a run (config_id + run_number or a “sample” run). Show calendar (e.g. month grid) with:
     - Colour or marker for each day: e.g. green = producing, red = power off, grey = outside operating window.
     - Tooltip or sidebar: electricity details (total power-off minutes, segments), production minutes, etc.
   - **Option B – Export only:** Export a CSV/JSON per run: one row per day (or per interval) with columns: date, producing_minutes, power_off_minutes, n_power_cuts, etc. User visualizes in Excel or another tool.
   - **Option C – Both:** Export + simple Streamlit calendar view.

3. **Scope of “year”**
   - Either: full simulation horizon mapped to calendar (e.g. 360 days from start_date), or: next 12 calendar months from start_date. Clarify with product owner.

4. **Machine-level view (optional)**
   - If state change log is per-machine, year view could show per-machine “running” vs “down” vs “heating” etc. over the year (e.g. one row per machine in a Gantt).

**Deliverable:** User can see a calendar of the run for the (simulated) year with production and electricity information; optionally export for external use.

---

## Dependencies and order

- **Phase 1** is required for Phase 2 (calendar mapping depends on schedule).
- **Phase 2** is required for Phase 3 (logs need calendar timestamps).
- **Phase 3** is required for Phase 4 (year view consumes logs).

Recommended order: **1 → 2 → 3 → 4**. Phases 1 and 2 can be partially parallelized (schedule + timestamp helper); 3 and 4 are sequential on top of 2.

---

## Rough effort (revision)

| Phase | Description | Effort (estimate) |
|-------|-------------|-------------------|
| 1 | Operating window in engine | 1–2 days |
| 2 | Calendar timeline + event timestamps | 2–3 days |
| 3 | Event/state logs (schema + instrumentation + export) | 2–3 days |
| 4 | Year view (UI and/or export) | 1–2 days |

**Total:** about **1.5–2 weeks** for full integration, including tests and light documentation.

---

## Open decisions

- Where to store operating schedule: new table vs JSON on `SimulationConfig` vs separate config file.
- Whether to persist event log in DB (e.g. `simulation_run_events`) or only in-memory + export.
- Default holiday list (e.g. UK, US, or configurable per deployment).
- Year view: Streamlit-only, export-only, or both.

---

## References

- `.cursor/SIMULATION_OPERATION.md` – Section 10 “Calendar + operating window (difficulty)”.
- Event-driven engine: `simulation_event_driven.py`; events: `simulation_events.py`.
- Current result shape: `SimulationResult` in `models.py`; `runner.run()` returns aggregated dict.
