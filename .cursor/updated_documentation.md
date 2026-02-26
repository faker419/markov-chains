# Factory Simulation — Complete Technical Reference
**Stochastic Capacity Simulator · Architecture, Data, Model & Cursor Implementation Guide**

> **Audience:** This document is the single source of truth for both human review and AI-assisted development (Cursor). It combines factory data analysis, confirmed design decisions, the revised database model, and a sequenced implementation plan. Supply this document to Cursor alongside `mermaid_full_graph.txt`, `production_values_cleaned.xlsx`, and `models.py`.

---

**Quick reference**

| Attribute | Value |
|---|---|
| Factory type | Plastics — Injection Moulding, Extrusion Blow, Stretch Blow |
| Machines in scope | 32 active (14 BM, 13 IM, 5 SBM) + planned BM15 |
| Historical dataset | 3,434 production records · Jan 8 – Sep 10 2025 |
| Backend | Python · SQLAlchemy · PostgreSQL (`markov_chains`) |
| Frontend | Streamlit (data entry + run config + results) |
| Simulation type | Discrete Event Simulation + Monte Carlo |
| Last updated | February 2026 |

---

## Table of Contents

1. [The Core Problem](#1-the-core-problem)
2. [Confirmed Design Decisions](#2-confirmed-design-decisions) ← **read this first, Cursor**
3. [Factory Architecture & Production Stages](#3-factory-architecture--production-stages)
4. [Machine State Machine](#4-machine-state-machine)
5. [Simulation Variables & Parameters](#5-simulation-variables--parameters)
6. [Production Calculation](#6-production-calculation)
7. [Historical Data Analysis](#7-historical-data-analysis)
8. [Data Anomalies & Calibration Warnings](#8-data-anomalies--calibration-warnings)
9. [Bottleneck Analysis](#9-bottleneck-analysis)
10. [Revised Database Model](#10-revised-database-model)
11. [Simulation Engine Architecture](#11-simulation-engine-architecture)
12. [Configuration Reference](#12-configuration-reference)
13. [Implementation Plan for Cursor](#13-implementation-plan-for-cursor)
14. [Known Issues & Open Questions](#14-known-issues--open-questions)
15. [Pre-Run Validation Checklist](#15-pre-run-validation-checklist)

---

## 1. The Core Problem

**What we are building:** A Stochastic Discrete Event Simulation (DES) + Monte Carlo engine that models an entire plastics factory, runs forward projections over a configurable horizon thousands of times, and identifies capacity gaps and investment priorities before they become real-world shortfalls.

> **Root tension:** The factory has three physically distinct production stages — Preform Injection, Stretch Blow Moulding, and Extrusion Blow Moulding / Direct Injection — that are tightly coupled by material flow but disrupted independently by power cuts, machine faults, and thermal recovery delays. A single 40-minute power cut on one preform injector can cascade into hours of starvation on downstream stretchers. Without WIP buffers and accurate state modelling, a naive simulation wildly over-estimates throughput.

### Five interlinked challenges

1. **Material dependency chain.** SBM machines consume preforms produced exclusively by IM1 & IM10. If either injector is down, the entire PET bottle line stalls — unless a WIP buffer exists to bridge the gap.

2. **Thermal inertia.** IM1 and IM10 carry hot runners requiring up to 4 hours of reheat after a cold start. The duration emerges from physical parameters (target temperature ÷ heat rate) rather than being hardcoded. Getting these parameters wrong changes capacity estimates dramatically.

3. **Mould mobility.** Moulds are not fixed to machines — multiple machines can run the same mould type, and the Mermaid graph encodes exactly which pairings are valid. The scheduler must respect this when assigning work.

4. **Factory-wide vs. machine-specific events.** Power cuts hit all machines simultaneously (Markov Chain). Maintenance hits individual machines probabilistically. Both must be handled without conflating them.

5. **Data quality anomalies.** The historical data contains Week 33 (Aug 11–16) where BM machines report injection-moulded products and IM machines report EBM products. SBM1 never appears at all. The simulation must be calibrated around these — not from them.

---

## 2. Confirmed Design Decisions

> ⚠️ **These three decisions supersede any earlier documentation or Cursor conversation history. They are final.**

### 2.1 No Tonnage System

**Removed entirely.** The Mermaid factory graph already encodes every valid machine-mould pairing explicitly as solid-line edges. Rebuilding that as a tonnage lookup is redundant complexity.

**What this means for the model:**
- `Machine.tonnage` — **removed**
- `Mould.tonnage_required` — **removed**
- `Mould.is_running_preform` — **removed** (thermal behaviour is now per-machine, not per-mould)
- `MachineMould` table — **kept**, but it is now a direct explicit compatibility list seeded from the Mermaid graph, not a tonnage-derived lookup

> **Cursor:** Remove all tonnage-related fields from Streamlit forms. The `MachineMould` seeding script reads the Mermaid graph and inserts one row per explicit machine→mould solid-line edge. No tonnage validation code anywhere in the codebase.

### 2.2 Event-Driven Simulation (Variable Time Steps)

**No fixed 10-minute grid.** A fixed time step wastes computation between events and introduces rounding error — a power cut at 14:23 should not get snapped to 14:20 or 14:30. The engine uses an event-priority queue (min-heap). The clock jumps to the exact timestamp of the next event. No wasted steps, no rounding.

**Simulation duration and Monte Carlo runs are both runtime inputs** — not hardcoded constants. They are set on `SimulationConfig` and passed to the engine at launch.

Runtime inputs:

| Parameter | Description |
|---|---|
| `simulation_days` | Forward horizon (e.g. 90, 180, 360) |
| `monte_carlo_runs` | Independent MC cycles (e.g. 100 quick / 500 full) |
| `alpha` | 0.0 = purely stochastic · 1.0 = weight toward historical rates |
| `warm_start` | If True, machines start at `preheat_target_temp`; if False, cold start from 0 °C |

Event types in the queue:

| Event | Scope | Description |
|---|---|---|
| `MachineFinishesBatch` | Per machine | Production run complete; scheduler assigns next mould |
| `PowerCutStart` | Factory-wide | Markov Chain fires outage; all machines → DOWN simultaneously |
| `PowerRestored` | Factory-wide | Power returns; machines begin reboot or resume directly |
| `RebootComplete` | Per machine | Electronics reboot done; proceed to HEATING or RUNNING |
| `PreheatComplete` | Per machine | Machine reaches `preheat_target_temp`; → RUNNING |
| `MaintenanceStart/End` | Per machine | Individual machine maintenance window |
| `ChangeoverStart/End` | Per machine | Mould swap; crane resource held during this period |
| `BufferCheck` | Per SBM machine | Check WIP buffer level; fire IDLE or RUNNING transition |

> **Cursor:** The engine (`simulation.py` or `engine.py`) must use `heapq` or equivalent. No loops over fixed time intervals. `SimulationConfig` stores `simulation_days` and `monte_carlo_runs` but the engine reads them as inputs — it does not hardcode 51,840 steps or any similar constant.

### 2.3 Per-Machine Thermal Model (Real °C Values)

**Replaced the old percentage-based system.** Instead of opaque `thermal_recovery_rate` (% per hour) and `thermal_decay_rate` (0–1 scale), each machine has three intuitive parameters in real °C units:

| Parameter | Unit | Description |
|---|---|---|
| `preheat_target_temp` | °C | Temperature the machine must reach before it can run. Set to `0` for machines needing no warm-up — they never enter HEATING state. |
| `heat_rate` | °C/min | How fast the machine gains temperature while actively heating. |
| `decay_rate` | °C/min | How fast the machine loses temperature when powered off or idle. |
| `current_temp` | °C | Live state tracked by the simulation engine at runtime. **Not persisted to the database** — it is a Python instance variable on the runtime machine object. |

Cold-start duration is not configured — it emerges from the physics:

```python
# Cold start time (minutes) = how long to heat from 0°C to target
cold_start_minutes = preheat_target_temp / heat_rate

# IM1 / IM10 example:
# preheat_target_temp = 220°C
# heat_rate           = 0.917 °C/min  (220 / 240 = 4-hour cold start)
# cold_start_minutes  = 240 min  ✓

# 10-minute power cut with decay_rate = 0.10 °C/min:
# temp_drop = 0.10 × 10 = 1°C  →  219°C remaining
# reheat needed = 1 / 0.917 ≈ 1 minute  (negligible)

# 4-hour power cut with decay_rate = 0.10 °C/min:
# temp_drop = 0.10 × 240 = 24°C  →  196°C remaining
# reheat needed = 24 / 0.917 ≈ 26 minutes
```

**Reference values for all machine classes:**

| Machine(s) | `preheat_target_temp` | `heat_rate` | `decay_rate` | `electronic_wait_min` | Notes |
|---|---|---|---|---|---|
| IM1 | 220 °C | 0.917 °C/min | 0.10 °C/min | 40 min | Hot-runner preform injector. 4-hr cold start. |
| IM10 | 220 °C | 0.917 °C/min | 0.10 °C/min | 40 min | Hot-runner preform injector. 4-hr cold start. |
| IM2–IM9 | 0 °C | 0 | 0 | 30 min | Direct injection — no preheat. Reboot only. |
| IM11–IM13 | 0 °C | 0 | 0 | 30 min | Direct injection — no preheat. Reboot only. |
| BM1–BM14 | 0 °C | 0 | 0 | 0 min | Extrusion blow — no reboot, no preheat. |
| SBM2–SBM6 | 0 °C | 0 | 0 | 0 min | Stretch blow — no reboot, no preheat. |

> **Note:** `electronic_wait_minutes` values above are starting estimates. Adjust based on actual reboot logs. The Streamlit machine form should accept any value ≥ 0 for all fields — the thermal fields simply default to `0` for non-IM machines.

> **Cursor:** The state machine in `machine.py` checks `current_temp >= preheat_target_temp` before transitioning HEATING → RUNNING. For machines with `preheat_target_temp = 0`, this check is always true — they skip HEATING entirely. `current_temp` is never written to the database.

---

## 3. Factory Architecture & Production Stages

The factory has four logical production stages. Stages 1 and 3 are dependent (preforms feed stretching); Stages 2 and 4 are independent parallel lines.

| Stage | Technology | Machines | Primary Output | Material Input |
|---|---|---|---|---|
| 1 — Preform Injection | Injection Moulding | IM1, IM10 | PET Preforms (13.5g – 67.5g) | PET resin pellets |
| 2 — Extrusion Blow Moulding (EBM) | Blow Moulding | BM1–BM14 | HDPE/PP/PVC bottles, jerry cans, covers | HDPE / PP / PVC extrudate |
| 3 — Stretch Blow Moulding (SBM) | Stretch Blow | SBM2–SBM6 (SBM1 inactive) | Finished PET bottles (55ml – 750ml) | Preforms from Stage 1 |
| 4 — Direct Injection | Injection Moulding | IM2–IM9, IM11–IM13 | Caps, covers, plugs, jars | PP / HDPE resin |

### 3.1 Preform Injection — Stage 1 Detail

IM10 and IM1 are the factory's only preform producers. Everything in Stage 3 is 100% dependent on them.

| Machine | Moulds Available | Active Moulds | Avg Daily Output | Total Jan–Sep 2025 |
|---|---|---|---|---|
| IM10 | 13.5g, 20g, 25g, 18g* | 13.5g, 20g, 25g | 14,761 units | 1,591,000 preforms |
| IM1 | 37g, 47g, 60g, 67.5g, 48g* | 47g, 60g, 67.5g | 6,426 units | 173,500 preforms |

*(\*) 18g and 48g moulds appear in the Mermaid diagram as unused (dashed lines). They exist physically but have no active production records in the dataset.*

### 3.2 SBM Fleet — Stage 3 Detail

Six SBM machines are configured (SBM1–SBM6). Only five appear in production data. SBM1 has zero records — status unknown (see §14).

| SBM Machine | Status | Primary Products | Preform Weight | Avg Daily Output |
|---|---|---|---|---|
| SBM1 | **INACTIVE — no data** | — | — | 0 |
| SBM2 | Active (low utilisation) | 160ml MP Round, 500ml R/F, 500ml Miss Paris | 25g, 37g, 47g | 3,621 units |
| SBM3 | Active (medium) | 250ml Septol, 250ml Biotol, 500ml variants | 25g, 37g, 47g | 4,451 units |
| SBM4 | Highest utilisation | 55ml MP Bottle (dominant), 80ml Blue Solo | 13.5g | 7,455 units |
| SBM5 | Active | 125ml Septol PET | 20g | 6,132 units |
| SBM6 | Active | 110ml MP Bottle | 20g | 5,023 units |

### 3.3 EBM Fleet — Stage 2 Detail

BM1–BM14 are extrusion blow moulding machines. BM15 exists in the Mermaid diagram but has zero production — unused/planned.

| Machine Group | Machines | Key Products | Mould Sharing |
|---|---|---|---|
| 125ml Rambo cluster | BM1–BM8, BM11, BM14 | 125ml White HDPE Rambo (dominant product) | All share EBM1 mould type |
| Supa Oil / ROPP | BM2, BM3, BM8, BM11, BM14 | 125ml Supa Oil, 125ml PP ROPP, 125ml PP 3CM | EBM14, EBM3, EBM11 moulds shared |
| Specialised | BM9, BM10, BM12, BM13 | Voom 500g, PVC RF 750ml, Septol 1L/2L, Jerry Cans 1L/4L | Mostly dedicated |
| Unused (planned) | BM15 | Septol Blue range, Miss Paris range, Mr Kleen 1L | All dashed / inactive |

### 3.4 Direct Injection — Stage 4 Detail

IM2–IM9 and IM11–IM13 produce caps, covers, plugs, and jars directly. Key details from the Mermaid diagram:

| Machine(s) | Primary Mould(s) | Cycle Time | Cavitation | Product |
|---|---|---|---|---|
| IM4 | Spout Red Cover (mould 1/3) | 18.5s @ 94.6% eff. | 24 | SCREW CAP/SPOUT 30mm RED |
| IM5 | Spout Red Cover (mould 2/3) | 17.5s @ 100% eff. | 24 | SCREW CAP/SPOUT 30mm RED |
| IM7 | Spout Red Cover (mould 3/3) | 19.0s @ 92.1% eff. | 24 | SCREW CAP/SPOUT 30mm RED |
| IM6 | Over Cap 63mm | 8.6s @ 25% eff. | 4 | 63ml AE White Cap |
| IM2 | Jar Container (Hot Runner) | 23.0s @ 100% eff. | 4 | 60g Bodyleen Jars |
| IM8 | Stick Fresh Cover (Hot Runner) | 20.0s @ 100% eff. | 12 | Stick Fresh Cover |
| IM8 | Inner Plug 21mm (Cold Runner) | 15.0s @ 100% eff. | 8 | 21mm Plugs |
| IM9 | Tamper Proof Cap (Cold Runner) | 23.6s @ 72% eff. | — | TP Transp. HDPE AE |
| IM11/IM12 | Over Cap 52mm (Hot Runner) | 20.0s @ 100% eff. | — | 52ml AE White Cap |

*The efficiency % in the Mermaid diagram accounts for cold runner waste and gate removal time. Use the stated cycle time directly — efficiency is already baked in.*

---

## 4. Machine State Machine

Every machine is always in exactly one of five states. Transitions are triggered by events in the queue.

| State | Who Can Be In It | Produces? | Exit Condition |
|---|---|---|---|
| `RUNNING` | All machine types | ✅ Yes — at full cycle rate | Power cut OR maintenance event fires |
| `DOWN` | All machine types | ❌ No | Power restored event fires |
| `REBOOTING` | IM machines only | ❌ No | `electronic_wait_minutes` elapses → HEATING or RUNNING |
| `HEATING` | IM1 and IM10 only | ❌ No | `current_temp >= preheat_target_temp` → RUNNING |
| `IDLE_WAITING_FOR_MATERIAL` | SBM machines only | ❌ No | Buffer check finds sufficient preforms → RUNNING |

### 4.1 Transition Rules

- **Power cut** is factory-wide (Markov Chain). All machines transition to `DOWN` simultaneously. Partial production credit is given for work elapsed since the last event.
- **BM machines:** `DOWN` → `RUNNING` directly on power restore. No reboot, no preheat.
- **SBM machines:** `DOWN` → `RUNNING` directly. No reboot, no preheat. Immediately fire a `BufferCheck` — if preforms were depleted during the outage, transition to `IDLE_WAITING_FOR_MATERIAL`.
- **IM machines (non-preform):** `DOWN` → `REBOOTING` (electronic_wait_minutes) → `RUNNING`. `preheat_target_temp = 0` so HEATING is skipped.
- **IM1 and IM10:** `DOWN` → `REBOOTING` (40 min) → `HEATING` (until `current_temp ≥ 220°C`) → `RUNNING`. Temperature decays during both `DOWN` and `REBOOTING` (machine is not actively heating until the HEATING state begins).
- **UPS machines:** if `has_ups = True`, skip `REBOOTING` entirely — `electronic_wait_minutes` is effectively 0 for any power event. Temperature recovery still applies if applicable.
- **WIP buffer decoupling (critical):** SBM machines check their buffer independently of upstream injector state. An SBM can resume `RUNNING` from its buffer even while IM1/IM10 are still in `HEATING`. Buffer availability is the only constraint, not upstream machine health.

---

## 5. Simulation Variables & Parameters

### 5.1 Per-Machine Parameters

| Parameter | Type | Description |
|---|---|---|
| `cycle_time_seconds` | Float, required | Seconds per mould cycle. Used to calculate output per elapsed time interval. |
| `electronic_wait_minutes` | Float | Minutes spent in REBOOTING after power restores. 0 for BM/SBM. |
| `preheat_target_temp` | Float (°C) | Target operating temperature. 0 = no warm-up needed. |
| `heat_rate` | Float (°C/min) | Temperature gained per minute while heating. |
| `decay_rate` | Float (°C/min) | Temperature lost per minute when powered off. |
| `has_ups` | Boolean | If True, skips REBOOTING state on power restore. |

### 5.2 Per-Component Parameters

| Parameter | Type | Description |
|---|---|---|
| `is_intermediate` | Boolean | True for preforms — they accumulate in a WIP buffer rather than counting toward demand fulfilment. |
| `initial_stock` | Float | WIP buffer level at simulation day 0. Must be > 0 for preform components. |
| `demand` | Float | Total units to produce over the simulation period (`simulation_days`). |

### 5.3 Per-Mould Parameters

| Parameter | Type | Description |
|---|---|---|
| `cavitation` | Integer | Parts produced per cycle. Multiplied against cycle rate to get units per time interval. |

### 5.4 Stochastic Variables (Sampled Each Run)

| Variable | Method | Scope | Notes |
|---|---|---|---|
| Power cut events | Markov Chain (P_fail, P_restore per time-of-day) | Factory-wide — all machines simultaneously | Monthly or seasonal probability schedule |
| Maintenance events | Poisson process per machine | Individual machine | Mean time between failures (MTBF) per machine class |
| Changeover duration | Normal distribution (mean ± std dev) | Per machine | Varies by changeover type: hot-hot, hot-cold, cold-cold |
| Crane availability | Priority queue (first-come-first-served) | Shared resource | When two machines need changeover simultaneously, one waits |
| Production per interval | Deterministic given state + cycle time | Per machine | Partial credit given for time elapsed before mid-interval power cut |

---

## 6. Production Calculation

### 6.1 Units Produced per Event Interval

Because the simulation is event-driven, production is calculated for the time elapsed between two consecutive events:

```python
def units_produced(machine, mould, elapsed_minutes):
    if machine.state != MachineState.RUNNING:
        return 0.0
    cycles = (elapsed_minutes * 60) / machine.cycle_time_seconds
    return cycles * mould.cavitation

# Example: IM4 running SCREW CAP mould
# cycle_time_seconds = 18.5s,  cavitation = 24
# elapsed = 60 minutes
# cycles  = (60 × 60) / 18.5 = 194.6 cycles
# units   = 194.6 × 24       = 4,670 caps
```

### 6.2 Partial Production on Interruption

When a power cut fires mid-interval, production credit is given for the portion elapsed before the cut:

```python
def handle_power_cut(event_time, machine):
    elapsed = event_time - machine.last_event_time
    machine.production += units_produced(machine, machine.current_mould, elapsed)
    machine.state = MachineState.DOWN
    machine.last_event_time = event_time
```

### 6.3 WIP Buffer Mechanics

| Action | Who | When | Effect |
|---|---|---|---|
| Produce to buffer | IM1 / IM10 | Every production interval (RUNNING) | `buffer[preform_type] += units_produced(elapsed)` |
| Consume from buffer | SBM machines | Every production interval (RUNNING) | `buffer[preform_type] -= units_consumed(elapsed)` |
| Buffer empty check | SBM machines | Before consuming each interval | If buffer == 0: → `IDLE_WAITING_FOR_MATERIAL` |
| Buffer refilled | Event fires | When injector produces above threshold | SBM: `IDLE` → `RUNNING` |

**WIP buffer sizing formula:**

```
initial_stock = downstream_rate (units/min) × worst_case_recovery_minutes

Worst case for IM1 / IM10:
  electronic_wait = 40 min
  thermal_recovery = 220 / 0.917 = 240 min
  total = 280 min

SBM4 example (13.5g preforms):
  rate = ~7,455 units/day ÷ 1,440 min = 5.2 units/min
  initial_stock = 5.2 × 280 = 1,456 units minimum
  Recommended: round up to 2,500 for safety margin
```

---

## 7. Historical Data Analysis

Nine months of production records (Jan–Sep 2025, 3,434 rows) reveal utilisation patterns, product concentration, and anomalies that must inform simulation calibration.

### 7.1 Machine Utilisation by Volume

| Rank | Machine | Total Output (units) | Active Days | Avg Daily | Role |
|---|---|---|---|---|---|
| 1 | IM4 | 11,441,000 | 175 | 65,377 | Dominant cap producer (SCREW CAP/SPOUT 30mm) |
| 2 | IM6 | 6,568,500 | 154 | 42,653 | Cap producer (63mm AE + SPOUT) |
| 3 | IM13 | 5,840,000 | 115 | 50,783 | TP cap producer |
| 4 | BM1 | 5,825,500 | 171 | 34,067 | Highest BM — 125ml Rambo dominant |
| 5 | IM5 | 4,656,000 | 146 | 31,890 | SPOUT cap producer |
| 6 | IM12 | 4,602,500 | 117 | 39,338 | 52ml AE cap |
| 7 | IM9 | 4,344,500 | 121 | 35,905 | Screw cover + 53mm jar covers |
| 8 | IM8 | 3,687,500 | 105 | 35,119 | Plugs, jar covers, stick fresh |
| 9 | BM8 | 3,603,000 | 152 | 23,704 | 125ml Rambo cluster |
| 10 | IM7 | 3,545,000 | 122 | 29,057 | SPOUT cap producer |
| — | SBM4 | 574,000 | 77 | 7,455 | Highest SBM — 55ml MP Bottle |
| — | IM3 | 60,000 | **1** | 60,000 | One-off emergency machine — exclude from baseline |
| — | BM10 | 25,400 | 10 | 2,540 | Very low utilisation — 750ml PVC RF |
| — | SBM1 | **0** | **0** | — | Never appears — status unknown |
| — | BM15 | **0** | **0** | — | Diagram shows unused / planned |

### 7.2 Preform Supply vs. SBM Demand (Critical Balance)

> **Critical finding:** IM10 produces ~1.59M preforms across 9 months (109 active days). IM1 adds ~173K preforms but is only active 27 days. The SBM fleet consumed ~1.66M bottle-equivalents over the same period. The PET line is running near capacity limit — essentially zero slack during any IM10 downtime event.

| Preform Weight | Producer | 9-Month Total | Main SBM Consumer | SBM Demand | Status |
|---|---|---|---|---|---|
| 13.5g | IM10 | 381,000 | SBM4 (55ml MP Bottle) | 552,000 | ⚠️ **DEFICIT** |
| 20g | IM10 | 1,055,500 | SBM5 (125ml Septol), SBM6 (110ml MP) | 786,000 | ✅ Small surplus |
| 25g | IM10 | 154,500 | SBM2/SBM3 (250ml variants) | 165,250 | ⚠️ Near breakeven |
| 37g | **None in data** | **0** | SBM2/SBM3 (500ml R/F, Hand Wash) | ~200,000+ | 🔴 **No supply recorded** |
| 47g | IM1 | 64,000 | SBM2/SBM3 (500ml Miss Paris, Septol) | 50,700 | ✅ Marginal surplus |
| 60g | IM1 | 64,000 | SBM3 (750ml PET Room Fresh) | Not in SBM data | ❓ Line not run yet |
| 67.5g | IM1 | 45,500 | SBM (1L Miss Paris) | SM14 = Unknown/unused | ❓ Mould not confirmed |

### 7.3 Mould Sharing — Multi-Machine Products

Products confirmed to be produced by multiple machines (validating the explicit compatibility model):

| Product | Machines | Notes |
|---|---|---|
| 125ml White HDPE Rambo | BM1–BM8, BM11, BM14, **IM9** | 10 BM + 1 IM — most shared product in factory |
| SCREW CAP/SPOUT 30mm RED | IM3, IM4, IM5, IM6, IM7, IM8 | 6 machines across 3 physical mould sets (1/3, 2/3, 3/3) |
| TP Transp. HDPE AE | BM14, IM8, IM13 | Cross-technology — EBM + IM both capable |
| 52ml AE White Cap | BM9, IM11, IM12 | Cross-technology sharing |
| 125ml White PP ROPP | BM3, BM8, BM11, BM14, IM4, IM13 | 4 BM + 2 IM |
| 125ml Yellow HDPE Supa Oil | BM2, BM3, BM14, IM10 | BM + IM cross-technology |
| 45mm Black Cover | BM6, IM8, IM11 | — |
| 20g Preform | IM9 (1 day only), IM10, BM11 (Week 33 anomaly) | BM11 entry is a data error |

---

## 8. Data Anomalies & Calibration Warnings

### 8.1 Week 33 Anomaly (Aug 11–16, 2025)

> **Exclude Week 33 from all downtime and failure-rate calibration.** During this week, BM machines report injection-moulded products (caps, covers, preforms) and IM machines report EBM/SBM products. This is almost certainly data-entry cross-contamination during a production surge. Total week output (3,503,700 units — the highest of any week) confirms genuine production occurred, but machine attribution is unreliable.

| Machine | Reported Product | Problem | Likely Reality |
|---|---|---|---|
| BM1 | SCREW CAP/SPOUT 30mm RED — 170,000 | BM machines don't make caps | IM machine data entered under BM1 |
| BM9 | 52ml AE White Cap — 60,000 | BM making AE cap | Cross-entry with IM11 or IM12 |
| BM11 | 20g Preform — 20,500 | BM machine making preforms | Cross-entry with IM10 |
| BM5 | 60g Bodyleen Jars — 30,000 | Could be valid — jars can be EBM | Possibly legitimate HDPE jar |
| BM14 | TP Transp. HDPE AE — 45,000 | TP normally from IM13 | Cross-entry or mould transfer |

### 8.2 Other Anomalies

| Observation | Detail | Implication |
|---|---|---|
| BM2, BM4–BM8 absent Weeks 34–37 | 6 machines missing same 4-week stretch | Likely planned shutdown/holiday. Model as seasonal downtime window, not random failure. |
| IM1 only active 27 days | vs IM10's 109 days | IM1 handles large preforms (37g–67.5g) for bigger PET bottles. Low demand, but any downtime halts 750ml PET and Miss Paris 500/1L lines. |
| IM3 appears once (Feb 13) | 60,000 SCREW CAP units | Emergency/borrowed machine. Exclude from baseline capacity. Add as optional scenario toggle. |
| BM10 only 10 active days | 750ml White PVC RF | Very low demand for this product line or separate planning cycle. |
| SBM1 zero records | All 9 months | Exclude from baseline. Add as inactive machine with scenario toggle for capacity sensitivity analysis. |
| IM9 produces "20g Preform" (1 day, 1,000 units) | IM9 is not a preform injector | Data entry error — exclude from preform supply calculations. |

---

## 9. Bottleneck Analysis

The Gap Analyzer classifies bottlenecks in the following priority order and makes purchase recommendations accordingly.

### Priority 1 — Material Starvation (WIP Buffer Depletion)

> **Highest priority.** SBM machines enter `IDLE_WAITING_FOR_MATERIAL` when the preform buffer empties. A full IM10 cold-start event (40 min reboot + 240 min heat = 280 min total) without adequate buffer costs SBM4 ~1,456 bottles per incident at its average production rate.

| Preform Type | Key Consumer | Consumer Rate | Min Buffer Needed | Current Risk |
|---|---|---|---|---|
| 13.5g | SBM4 | ~5.2 units/min | ~1,500 units (280-min cover) | 🔴 HIGH — supply deficit confirmed |
| 20g | SBM5 + SBM6 | ~7.8 units/min combined | ~2,200 units | ⚠️ MEDIUM — surplus exists but no buffer data |
| 25g | SBM2 + SBM3 | ~3.5 units/min | ~980 units | ⚠️ MEDIUM — near breakeven supply |
| 37g | SBM2 + SBM3 | ~3.3 units/min | ~920 units | 🔴 CRITICAL — no recorded supply |

**Recommendation:** Increase `initial_stock` for 13.5g preforms to 2,500. Confirm 37g supply chain before modelling the 500ml R/F line.

### Priority 2 — Electronic Wait (Power Restoration Delay)

Injector machines require ~40 minutes of electronics reboot after every power restoration. In a factory with frequent load-shedding, this becomes the dominant dead time.

**UPS recommendation fires when:**
- `electronic_wait_ratio = electronic_wait / total_downtime > 50%`, OR
- `electronic_wait_minutes > thermal_wait_minutes`

UPS on IM1 and IM10 specifically eliminates the 40-minute reboot for short outages, preserving thermal state and allowing near-immediate resumption. Cost-effectiveness is highest here — UPS is far cheaper than additional machines.

### Priority 3 — Thermal Wait (Heat-Up After Cold Start)

With `decay_rate = 0.10 °C/min`, a 10-minute cut causes only 1°C loss — no meaningful reheat. A 4-hour outage causes 24°C loss requiring ~26 minutes reheat. A full cold start from 0°C requires 240 minutes. The key is correctly setting `decay_rate` for IM1 and IM10.

### Priority 4 — Physical Capacity

When machines are efficient but total capacity is insufficient:

- **BM Rambo cluster:** 10 machines share the same mould type. If mould inventory is 1, only one machine can run it simultaneously — the scheduler must enforce this.
- **SBM4 near capacity:** 7,455 units/day. If 55ml MP Bottle demand grows or SBM1 remains offline, this hits a hard ceiling.
- **IM4 critical:** 11.4M units in 9 months from one machine. Backup machines (IM5, IM6, IM7) exist but each has lower individual throughput.

---

## 10. Revised Database Model

The complete model is in `models.py` (supplied alongside this document). This section explains the structure.

### 10.1 What Changed from the Previous Version

| Item | Old | New | Reason |
|---|---|---|---|
| `Machine.tonnage` | `Column(Integer)` | **REMOVED** | Tonnage system dropped |
| `Mould.tonnage_required` | `Column(Integer)` | **REMOVED** | Tonnage system dropped |
| `Mould.is_running_preform` | `Column(Boolean)` | **REMOVED** | Thermal is per-machine now |
| `Machine.thermal_recovery_rate` | Float, % per hour | **REMOVED** | Replaced by °C model |
| `Machine.thermal_decay_rate` | Float, 0–1 scale | **REMOVED** | Replaced by °C model |
| `Machine.preheat_target_temp` | — | `Column(Float)`, default 0 | New: target °C |
| `Machine.heat_rate` | — | `Column(Float)`, default 0 | New: °C/min gained |
| `Machine.decay_rate` | — | `Column(Float)`, default 0 | New: °C/min lost |
| `MachineMould` semantics | Tonnage-derived lookup | **Explicit compatibility list** | Seeded from Mermaid graph |
| `ProductionHistory` | Present | **REMOVED** | Prefer `DowntimeEvent` |

### 10.2 Complete Table Reference

#### Core Factory Objects

| Table | Purpose | Key Columns |
|---|---|---|
| `machines` | One row per physical machine | `name`, `machine_type`, `has_ups`, `cycle_time_seconds`, `electronic_wait_minutes`, `preheat_target_temp`, `heat_rate`, `decay_rate` |
| `moulds` | One row per mould tool | `name`, `cavitation`, `description` |
| `machine_moulds` | Which moulds can run on which machines | `machine_id`, `mould_id` |
| `mould_inventory` | How many physical copies of each mould exist | `mould_id`, `quantity_available`, `quantity_damaged` |
| `mould_assignments` | Which mould is currently mounted on each machine | `machine_id`, `mould_id`, `is_active`, `assigned_at` |

#### Components & Process Flows

| Table | Purpose | Key Columns |
|---|---|---|
| `components` | Finished products and intermediate WIP (preforms) | `name`, `demand`, `is_intermediate`, `initial_stock` |
| `component_moulds` | Links component to the mould(s) that produce it | `component_id`, `mould_id` |
| `component_processes` | Defines the production route for each component | `component_id`, `process_type`, `injection_mould_id`, `stretch_mould_id`, `blow_mould_id`, `allowed_preform_ids` |

`process_type` values:
- `DIRECT_BLOW` — BM machine → finished component directly
- `DIRECT_INJECTION` — IM machine → finished component directly
- `INJECTION_STRETCH` — IM → preform (WIP buffer) → SBM → finished bottle

`allowed_preform_ids` is a JSON array of `Component` IDs representing which preform types the stretch mould accepts. Example: `"[3, 4]"` means both 20g and 25g preforms are valid inputs.

#### Simulation Config & Results

| Table | Purpose | Key Columns |
|---|---|---|
| `simulation_config` | Parameters for one simulation run set | `name`, `alpha`, `simulation_days`, `monte_carlo_runs` |
| `component_demands` | Per-component demand targets for a config | `config_id`, `component_id`, `demand` |
| `simulation_results` | Output of each individual Monte Carlo run | `config_id`, `run_number`, `total_production`, `electronic_wait_minutes`, `thermal_wait_minutes`, `material_starvation_minutes` |
| `gap_analysis` | Post-simulation bottleneck analysis | `config_id`, `p10_production`, `shortfall`, `avg_electronic_wait_minutes`, `recommendation_details` |
| `downtime_events` | Historical downtime records for calibration | `machine_id`, `start_time`, `end_time`, `duration_minutes`, `reason` |

---

## 11. Simulation Engine Architecture

### 11.1 Engine Type

The simulation combines two methodologies:

- **Discrete Event Simulation (DES):** An event-priority queue (`heapq`) processes events in exact chronological order. No wasted computation between events, no rounding to fixed time boundaries.
- **Monte Carlo sampling:** Each run draws fresh random samples for all stochastic variables. Running 500+ independent cycles produces P10/P50/P90 production distributions.

### 11.2 Core Modules

| Module | File | Responsibility |
|---|---|---|
| Database Models | `models.py` | All SQLAlchemy table definitions — PostgreSQL-backed |
| Simulation Engine | `simulation.py` / `engine.py` | Event queue, Markov Chain power events, WIP buffer, scheduler |
| Machine Simulator | `machine.py` | State machine per machine, thermal model, production calculation |
| Gap Analyzer | `analyzer.py` | Bottleneck classification, UPS/machine/mould recommendations |
| Monte Carlo Runner | `run_sim.py` | Outer loop: N runs, aggregate P10/P50/P90, write results to DB |
| Streamlit UI | `streamlit_app.py` | Data entry, run config, results dashboard |

### 11.3 Process Flow Dependencies (replaces old BOM)

The `ComponentProcess` table enforces production dependencies:

| Sequence | Process | Example | Dependency |
|---|---|---|---|
| 1 | Preform Injection | IM10 produces 20g preforms → WIP buffer | None (raw material) |
| 2 | Direct Injection / EBM | IM4 produces SCREW CAP / BM1 produces Rambo bottle | None (independent) |
| 3 | Stretch Blow Moulding | SBM5 converts 20g preforms → 125ml Septol PET | Requires Stage 1 buffer |

### 11.4 Auto-Assignment Scheduler Logic

When a machine finishes a batch or becomes free:

1. Scan remaining demand — identify products with the largest gap between target and current production
2. Filter eligible moulds — only moulds listed in `MachineMould` for this machine
3. Check material availability — if product needs a preform, verify WIP buffer level
4. Check mould inventory — if mould is already mounted on another machine and only one copy exists, skip
5. Assign highest-priority eligible product — generate `ChangeoverStart/End` pair if mould swap needed
6. Track crane usage — if changeover requires crane and crane is busy, machine waits in queue

---

## 12. Configuration Reference

### 12.1 Cycle Times from Historical Data

Where the Mermaid diagram gives explicit cycle times (DI1–DI30 entries), use those directly. Where not given, back-calculate:

```
cycle_time_seconds = (active_minutes_per_day × 60) / (daily_output / cavitation)

Example: IM10 producing 20g preforms
  daily_output      = 16,238 units
  assumed cavitation = 8 cavities
  uptime            ≈ 80% of 1,440 min = 1,152 min
  cycles/day        = 16,238 / 8 = 2,030
  cycle_time        = (1,152 × 60) / 2,030 ≈ 34 seconds
```

Known cycle times from the Mermaid diagram:

| Machine | Product / Mould | Cycle Time | Source |
|---|---|---|---|
| IM4 | SCREW CAP (mould 1/3) | 18.5s | Mermaid DI1: 94.6% eff. |
| IM5 | SCREW CAP (mould 2/3) | 17.5s | Mermaid DI28: 100% eff. |
| IM7 | SCREW CAP (mould 3/3) | 19.0s | Mermaid DI30: 92.1% eff. |
| IM6 | Over Cap 63mm | 8.6s | Mermaid DI13: 25% eff. |
| IM2 | Jar Container (Hot Runner) | 23.0s | Mermaid DI7: 100% eff. |
| IM8 | Stick Fresh Cover | 20.0s | Mermaid DI26: 100% eff. |
| IM8 | Inner Plug 21mm | 15.0s | Mermaid DI8: 100% eff. |
| IM9 | Tamper Proof Cap | 23.6s | Mermaid D28: 72% eff. |
| IM11/IM12 | Over Cap 52mm | 20.0s | Mermaid DI2/D20: 100% eff. |

### 12.2 Recommended Simulation Run Sequence

Run in this order to validate incrementally:

1. **Baseline validation:** 30 days, 100 cycles. Compare P50 output to actual historical averages for the same machines and months. Fix any systematic over/under-production before proceeding.
2. **WIP sensitivity:** 360 days, `initial_stock = 0 vs 1,000 vs 2,500` for 13.5g preforms. Quantify SBM4 material starvation minutes to justify buffer investment.
3. **Power event stress test:** High power-cut frequency (daily 40-min cuts). Compare `electronic_wait` vs `thermal_wait` to get UPS ROI estimate.
4. **Full Monte Carlo:** 360 days, 500 cycles. Review P10/P50/P90 gap vs annual demand targets. Identify which products miss at P10.
5. **Capacity expansion scenarios:** Re-run with SBM1 activated, or with extra 13.5g mould / IM10 double-shift. Quantify throughput gain.

---

## 13. Implementation Plan for Cursor

Implement in this order. Each phase should be independently testable before moving to the next.

### Phase 1 — Database & Models

> ⚠️ Use `models.py` exactly as supplied. Do not re-add `tonnage`, `is_running_preform`, or the old thermal fields.

1. `python main.py --init-db` — run `Base.metadata.create_all()` to create all tables
2. Write `seed_from_mermaid.py` — parse `mermaid_full_graph.txt` solid-line edges, insert `Machine`, `Mould`, `MachineMould`, `ComponentMould` rows
3. Validate seed: query `MachineMould` and confirm BM1 → EBM1 (125ml Rambo), IM4 → DI1 (Spout Red Cover), IM10 → M13 (13.5g Preform), etc.
4. Set thermal parameters for IM1 and IM10: `preheat_target_temp=220`, `heat_rate=0.917`, `decay_rate=0.10`, `electronic_wait_minutes=40`
5. All other machines: `preheat_target_temp=0`, `heat_rate=0`, `decay_rate=0`

### Phase 2 — Streamlit Data Entry Forms

1. **Machines form:** `name`, `machine_type` (dropdown), `has_ups` (checkbox), `cycle_time_seconds`, `electronic_wait_minutes`, `preheat_target_temp`, `heat_rate`, `decay_rate`. Auto-fill thermal fields to 0 when `machine_type = BLOW` or `STRETCHER`.
2. **Moulds form:** `name`, `cavitation`, `description`. No tonnage field.
3. **Machine-Mould compatibility:** Multi-select on machine form showing all moulds. Or auto-populated from Mermaid seed.
4. **Components form:** `name`, `demand`, `is_intermediate` (checkbox), `initial_stock` (shown only when `is_intermediate = True`), `process_type` dropdown.
5. **Component Process form:** `process_type` drives which mould fields appear. `INJECTION_STRETCH` shows `injection_mould` + `stretch_mould` + `allowed_preform_ids` picker.
6. **Simulation Config form:** `name`, `simulation_days` (slider 30–720), `monte_carlo_runs` (slider 50–1000), `alpha` (slider 0.0–1.0), `warm_start` (checkbox). Per-component demand table below.

### Phase 3 — Core Simulation Engine

1. **`MachineSimulator` class (`machine.py`):** Holds `state`, `current_temp`, `last_event_time`. Methods: `produce(elapsed_minutes)`, `handle_power_cut(event_time)`, `handle_power_restore(event_time)`, `check_buffer()`. Implements all transitions from §4.
2. **Event queue (`engine.py`):** `heapq` of `(timestamp, event_type, machine_id, payload)`. Loop: pop earliest event → process → push new events → advance clock.
3. **Markov Chain power events:** Factory-wide. One set of `(P_up→down, P_down→up)` per time-of-day window. `PowerCutStart` fires → all machines receive it simultaneously.
4. **WIP buffer:** `dict` keyed by preform `component_id`. IM1/IM10 add to it. SBM machines deduct from it. `BufferCheck` event fires when buffer drops below threshold.
5. **Scheduler:** On `MachineFinishesBatch`, find highest-demand product whose mould is in `MachineMould` for this machine and whose material is available. If different mould needed, fire `ChangeoverStart/End` pair.

### Phase 4 — Monte Carlo Runner

1. Outer loop: run engine N times (`monte_carlo_runs`), each with a different random seed
2. After each run, write one `SimulationResult` row
3. After all runs, compute P10/P50/P90 over `total_production` and all wait columns
4. Write one `GapAnalysis` row with bottleneck classification and `recommendation_details` JSON

### Phase 5 — Gap Analyzer

1. **Bottleneck priority:** (1) `material_starvation_minutes > threshold` → recommend WIP buffer increase; (2) `electronic_wait_ratio > 50%` → recommend UPS on specific machines; (3) thermal dominant → recommend machine/shift; (4) physical → recommend mould/machine purchase
2. **UPS logic:** fires when `avg_electronic_wait / avg_downtime > 0.5` OR `electronic_wait > thermal_wait`; name the specific machines to fit UPS to
3. **Output:** `recommendation_details` as JSON; Streamlit renders as formatted cards

### Phase 6 — Results Dashboard

1. Summary cards: P10/P50/P90 vs demand target, fulfilment rate per product
2. Bottleneck chart: stacked bar of `electronic_wait / thermal_wait / material_starvation / running` per machine
3. WIP buffer chart: buffer level over simulated time for each preform type
4. Recommendations panel: rendered from `GapAnalysis.recommendation_details`

---

## 14. Known Issues & Open Questions

> Cursor should not invent answers to these. Leave configurable hooks and flag them in the UI.

| # | Issue | Impact | Recommended Approach |
|---|---|---|---|
| 1 | **37g preform supply gap** — no IM machine produces 37g preforms in the data, but SBM2/SBM3 consume them | 500ml R/F and Hand Wash lines have no modelled upstream supply | Add a configurable `external_stock` input for 37g preforms in the Streamlit config. IM1 likely runs the 37g mould on unrecorded days — confirm with factory. |
| 2 | **SBM1 never appears** — status unknown | If available, adds ~20% SBM capacity | Add SBM1 as an inactive machine. Provide a Streamlit toggle to activate it for scenario testing. |
| 3 | **IM3 emergency machine** — appeared once | Inflates cap capacity if included | Exclude from baseline. Add as optional scenario toggle ("emergency machine available"). |
| 4 | **Week 33 anomaly** — cross-machine product entries | Wrong failure rates if used for calibration | Filter out 2025-08-11 to 2025-08-16 from all `DowntimeEvent` calibration queries. |
| 5 | **Temperature during REBOOTING** — is the barrel heating or not? | Affects HEATING duration after reboot | Default: machine cools during DOWN and REBOOTING (no active heating). HEATING state begins only after reboot completes. Make this a configurable boolean per machine if needed. |
| 6 | **Changeover time distribution** — not yet defined | Dead time between runs affects crane availability | Add `changeover_mean_minutes` and `changeover_std_minutes` to `MachineMould` table. |

---

## 15. Pre-Run Validation Checklist

Before running the first simulation:

- [ ] All components have `demand` set (total units over `simulation_days`)
- [ ] Intermediate components (preforms) have `is_intermediate = True` and `initial_stock > 0`
- [ ] Every machine has `cycle_time_seconds` set and > 0
- [ ] IM1 and IM10 have `preheat_target_temp = 220`, `heat_rate = 0.917`, `decay_rate = 0.10`
- [ ] All BM and SBM machines have `preheat_target_temp = 0`
- [ ] `MachineMould` seeded from Mermaid graph solid-line edges only
- [ ] `MouldInventory` set for all moulds (`quantity_available` ≥ 1)
- [ ] `MouldAssignment` set to indicate starting mould on each machine
- [ ] `ComponentProcess` defined for every component (process_type + mould linkages)
- [ ] `allowed_preform_ids` set correctly for all `INJECTION_STRETCH` processes
- [ ] Week 33 (2025-08-11 to 2025-08-16) excluded from `DowntimeEvent` calibration
- [ ] SBM1 and IM3 excluded from baseline model (or flagged as scenario-only)
- [ ] `simulation_days` and `monte_carlo_runs` set as runtime inputs, not hardcoded
- [ ] `warm_start` flag defined and respected by the engine's machine initialisation

---

*Document compiled from: `production_values_cleaned.xlsx` (3,434 records), `mermaid_full_graph.txt`, `overview_from_cursor.txt` (Cursor session history), design clarification conversations, and `models.py` (the canonical database schema). February 2026.*