# Complete Implementation Guide - A to Z

## Overview
This document provides a complete step-by-step guide for implementing and using the Stochastic Capacity Simulator with all recent improvements including WIP buffers, tonnage compatibility, and machine-specific penalties.

---

## Part 1: System Architecture

### 1.1 Core Components

**Database Models** (`models.py`):
- `Product`: Finished products with yearly demand
- `Component`: Components with WIP buffer support (`is_intermediate`, `initial_stock`)
- `Machine`: Machines with tonnage and penalty constants
- `Mould`: Moulds with tonnage compatibility (no direct machine link)
- `MachineMould`: Many-to-many relationship (tonnage-based compatibility)
- `ComponentMould`: Links components to moulds that create them
- `BOM`: Bill of Materials with `sequence_order` for processing order
- `DowntimeEvent`: Simplified downtime tracking (preferred over ProductionHistory)
- `SimulationConfig`: Configuration with product reference
- `SimulationResult`: Results with material starvation tracking
- `GapAnalysis`: Purchase recommendations

**Simulation Engine** (`simulation.py`):
- 10-minute micro-step simulation (51,840 steps for 360 days)
- WIP buffer accumulation/drainage
- Tonnage-based mould assignment
- BOM sequence processing
- Power event generation (Markov Chain)
- **Factory-wide power events**: Power cuts affect all machines simultaneously

**Machine Simulator** (`machine.py`):
- State machine: RUNNING, DOWN, REBOOTING, HEATING, IDLE_WAITING_FOR_MATERIAL
- Machine-specific penalty constants
- Mould-based thermal penalty logic
- Material availability checking
- Discrete cycle calculation (when `cycle_time_seconds` is provided)

**Gap Analyzer** (`analyzer.py`):
- Identifies bottlenecks (Electronic, Thermal, Material Starvation, Physical)
- Recommends purchases (UPS, Machines, Moulds, WIP Buffer increases)
- Cost-effectiveness analysis: Prioritizes UPS when electronic wait > 50% of total downtime

---

## Part 2: Key Concepts

### 2.1 Tonnage Compatibility
- **Problem**: A 330T mould cannot fit on a 180T machine
- **Solution**: Moulds specify `tonnage_required`, machines specify `tonnage`
- **Benefit**: Moulds can "hop" between machines of same tonnage
- **Implementation**: `MachineMould` table links compatible pairs

### 2.2 Mould-Based Thermal Penalty
- **Problem**: Thermal penalty should follow the mould, not the machine
- **Solution**: `Mould.is_running_preform` determines thermal penalty
- **Benefit**: Any injector can produce preforms; penalty is configuration-dependent
- **Implementation**: Machine checks `current_mould_is_preform` for thermal logic

### 2.3 BOM Processing Sequence
- **Problem**: Production must follow sequence (preform → stretch → bottle)
- **Solution**: `BOM.sequence_order` enforces processing order
- **Benefit**: Simulation respects real-world production dependencies
- **Implementation**: BOM entries sorted by `sequence_order` before processing

### 2.4 WIP Buffer System
- **Problem**: Stretchers stop immediately when injectors go down (even for 5 minutes)
- **Solution**: WIP buffers store intermediate components (preforms)
- **Benefit**: Stretchers continue working during short injector downtime
- **Implementation**: 
  - Producers (injectors) accumulate to buffer
  - Consumers (stretchers) drain from buffer
  - Buffer empty = `IDLE_WAITING_FOR_MATERIAL` state
- **Critical Behavior**: Stretcher buffer check is **independent of Injector state**
  - Stretcher can consume from buffer even when Injector is in HEATING or REBOOTING state
  - Buffer availability is the only constraint, not upstream machine health

---

## Part 3: Database Setup

### 3.1 Initial Setup

```bash
# 1. Create database
createdb markov_chains

# 2. Set PostgreSQL password (if needed)
sudo -u postgres psql -c "ALTER USER issa WITH PASSWORD 'your_password';"

# 3. Create .pgpass file
echo 'localhost:5432:markov_chains:issa:your_password' >> ~/.pgpass
chmod 600 ~/.pgpass

# 4. Initialize schema
source venv/bin/activate
python main.py --init-db
```

### 3.2 Migration from Old Schema

If you have existing data, run migration SQL (see `MODEL_CHANGES_DOCUMENTATION.md` section 3).

---

## Part 4: Data Entry Workflow

### 4.1 Step-by-Step Data Entry

**1. Create Products**
- Go to Streamlit → Data Management → Products
- Enter product name and **yearly demand** (not daily)
- Example: "Bottle", 3,650,000 units/year

**2. Create Components**
- Go to Data Management → Components
- For intermediate components (preforms):
  - Check "Is Intermediate Component (WIP Buffer)"
  - Set "Initial Stock" (e.g., 10,000 units)
- For direct components (caps):
  - Leave unchecked (no WIP buffer)

**3. Create Machines**
- Go to Data Management → Machines
- Enter:
  - Name, Type, **Tonnage** (330T, 210T, 180T)
  - **Cycle Time (seconds)** (REQUIRED: e.g., 18 seconds per cycle)
  - **Electronic Wait Minutes** (default 40.0)
  - **Thermal Recovery Rate** (default 0.25 = 25%/hr)
  - **Thermal Decay Rate** (see important note below)
  - UPS status

**⚠️ Important: Cycle Time (seconds)**
- **REQUIRED**: Time per cycle in seconds (e.g., 18 seconds)
- **Production Calculation**: `(600 / cycle_time) × mould_cavitation` per 10-minute step
- **Example**: 
  - Machine cycle time: 18 seconds
  - Mould cavitation: 20 cavities
  - Calculation: (600/18) × 20 = 666.67 units per 10-minute step
- **Note**: Production depends on the mould's cavitation, so the same machine produces different amounts with different moulds

**⚠️ Important: Thermal Decay Rate**
- **Default 1.0 (Immediate)**: Machine loses all heat instantly when power goes off
  - **Warning**: Even a 1-minute power flicker will force a full 4-hour reheat
  - Use only if your machines lose heat immediately
- **Recommended 0.1 (Gradual)**: Machine loses 10% of heat per hour
  - More realistic for machines that hold heat
  - Short power flickers won't trigger full reheat
  - Example: 10-minute outage with 0.1 decay = ~1.7% heat loss (minimal impact)
- **Conservative Values**: 
  - 0.1 = 10% per hour (good for well-insulated machines)
  - 0.05 = 5% per hour (very well insulated)
  - 0.2 = 20% per hour (moderate insulation)

**4. Create Moulds**
- Go to Data Management → Moulds
- Enter:
  - Name, **Tonnage Required** (must match machine tonnage)
  - Cavitation, **Is Running Preform** (for thermal penalty)
- **No machine_id** - compatibility is by tonnage

**5. Link Moulds to Machines**
- In Mould form, select compatible machines (by tonnage)
- System creates `MachineMould` relationships

**6. Link Components to Moulds**
- In Component form, select moulds that create this component
- System creates `ComponentMould` relationships

**7. Create BOM**
- Go to Data Management → BOM
- For each product-component pair:
  - Select Product and Component
  - Set Quantity and Process Step
  - **Set Sequence Order** (1 = first, 2 = second, etc.)

---

## Part 5: Running Simulations

### 5.1 Via Streamlit (Recommended)

```bash
streamlit run streamlit_app.py
```

**Steps:**
1. Configure database connection in sidebar
2. Select Product (uses yearly demand) or enter Custom Demand
3. Set Alpha (historical bias), Days, Runs
4. Click "Run Simulation"
5. View results in Results and Analysis tabs

### 5.2 Via Command Line

```bash
python main.py \
  --alpha 0.5 \
  --demand 10000 \
  --days 360 \
  --runs 1000
```

---

## Part 6: Understanding Results

### 6.1 Simulation Results

**Key Metrics:**
- `total_production`: Total finished products produced
- `total_downtime_minutes`: Total machine downtime
- `total_electronic_wait_minutes`: Time spent rebooting electronics
- `total_thermal_wait_minutes`: Time spent heating up
- `total_material_starvation_minutes`: Time spent waiting for WIP buffer
- `final_wip_buffers`: Final WIP buffer levels

### 6.2 Gap Analysis

**Bottleneck Priority:**
1. **Material Starvation** (highest): WIP buffers running empty
2. **Electronic Wait**: Machines waiting for reboot
3. **Thermal Wait**: Machines waiting for heat-up
4. **Physical Bottleneck**: Machines efficient but insufficient capacity

**Recommendations:**
- **WIP_BUFFER**: Increase `initial_stock` or add producer machines
- **UPS**: Add UPS units to injectors (prioritized when electronic wait > 50% of total downtime)
- **MACHINE**: Add machines for thermal bottleneck
- **MOULD**: Add moulds for physical bottleneck

**UPS Recommendation Logic:**
- System calculates `electronic_wait_ratio = electronic_wait / total_downtime`
- UPS is prioritized (high priority) when:
  - `electronic_wait_ratio > 50%` (majority of downtime is electronic), OR
  - `electronic_wait > thermal_wait` (primary bottleneck)
- Cost-effectiveness: UPS is recommended as cheaper alternative to new machines when electronic wait dominates

---

## Part 7: Configuration Guidelines

### 7.1 Setting Initial Stock (WIP Buffer)

**Formula:**
```
initial_stock = downstream_rate × safety_hours
```

**Example:**
- Stretcher rate: 600 units/hour
- Safety buffer: 4 hours
- `initial_stock = 600 × 4 = 2,400 units`

**Rule of Thumb:**
- Cover at least 2-4 hours of downstream consumption
- More for unreliable upstream machines
- Less for stable production

### 7.2 Machine Penalty Constants

**Electronic Wait Minutes:**
- Injectors: 20-60 minutes (default 40.0)
- Stretchers/Blow: 0 minutes

**Thermal Recovery Rate:**
- Preform moulds: 0.25 (25%/hr = 4hr cold start)
- Other moulds: 0.0

**Thermal Decay Rate:**
- **1.0 (Immediate)**: Machine loses all heat instantly when power goes off
  - ⚠️ **Warning**: Even a 1-minute power flicker forces full 4-hour reheat
  - Use only if machines lose heat immediately (rare)
- **0.1 (Gradual)**: Machine loses 10% of heat per hour (recommended)
  - More realistic for machines that hold heat
  - Short outages (5-10 minutes) cause minimal heat loss
  - Example: 10-minute outage = ~1.7% heat loss (no reheat needed)
- **Other Values**:
  - 0.05 = 5% per hour (very well insulated machines)
  - 0.2 = 20% per hour (moderate insulation)
  - 0.5 = 50% per hour (poor insulation)
- **Rule of Thumb**: If your machines hold heat for 30+ minutes, use 0.1 or lower

**Cycle Time (seconds):**
- **REQUIRED**: Time per cycle in seconds (e.g., 18 seconds)
- **Production Calculation**: `(600 / cycle_time) × mould_cavitation` per 10-minute step
- **Example**: 
  - Machine cycle time: 18 seconds
  - Mould cavitation: 20 cavities
  - Calculation: `(600/18) × 20 = 666.67` units per 10-minute step
- **Note**: Production depends on the mould's cavitation, so the same machine produces different amounts with different moulds

### 7.3 Tonnage Values

**Common Values:**
- 330T: Large machines
- 210T: Medium machines
- 180T: Small machines

**Rule:**
- Mould `tonnage_required` must match Machine `tonnage` for compatibility

---

## Part 8: Troubleshooting

### 8.1 Common Issues

**Issue: "No compatible moulds found"**
- **Cause**: Mould tonnage doesn't match machine tonnage
- **Fix**: Check `Mould.tonnage_required` matches `Machine.tonnage`

**Issue: "Material starvation but buffer not empty"**
- **Cause**: Component not marked as `is_intermediate`
- **Fix**: Mark component as intermediate in Component form

**Issue: "Production stops immediately on power flicker"**
- **Cause**: `initial_stock` is too low or zero
- **Fix**: Increase `Component.initial_stock` for intermediate components

**Issue: "BOM processing out of order"**
- **Cause**: `sequence_order` not set correctly
- **Fix**: Set `sequence_order` in BOM entries (1, 2, 3, etc.)

**Issue: "Full 4-hour reheat after 1-minute power flicker"**
- **Cause**: Thermal Decay Rate set to 1.0 (immediate)
- **Fix**: Use 0.1 (gradual) if machines hold heat. See Part 4.1, Step 3 for guidance.

### 8.2 Validation Checklist

Before running simulation:
- [ ] All products have yearly demand set
- [ ] Intermediate components have `is_intermediate=True` and `initial_stock>0`
- [ ] Machines have tonnage set
- [ ] Moulds have `tonnage_required` matching machine tonnage
- [ ] Moulds linked to machines via MachineMould
- [ ] Components linked to moulds via ComponentMould
- [ ] BOM entries have `sequence_order` set
- [ ] Machine penalty constants are set

---

## Part 9: Example Scenario

### 9.1 Setup

**Product:**
- Name: "Bottle"
- Yearly Demand: 3,650,000 units

**Components:**
- "preform" (is_intermediate=True, initial_stock=10,000)
- "cap" (is_intermediate=False)

**Machines:**
- Injector #1 (330T, electronic_wait=40min, thermal_recovery=0.25, thermal_decay=0.1)
- Injector #2 (330T, electronic_wait=40min, thermal_recovery=0.25, thermal_decay=0.1)
- Stretcher #1 (180T)

**Moulds:**
- Preform Mould (330T, is_running_preform=True, cavitation=4)
- Cap Mould (330T, is_running_preform=False, cavitation=6)
- Stretcher Mould (180T, cavitation=2)

**BOM:**
1. Bottle → preform (sequence_order=1, process="Preform Injection")
2. Bottle → cap (sequence_order=2, process="Direct Injection")
3. Bottle → preform (sequence_order=3, process="Stretching")

### 9.2 Simulation Flow

**Every 10-minute step:**
1. Check power status (Markov Chain) - **factory-wide event** (affects all machines)
2. Step all machines:
   - Injectors produce → add to WIP buffer (even if in HEATING state, production resumes when ready)
   - Stretcher checks buffer → if empty, enter IDLE_WAITING_FOR_MATERIAL
   - Stretcher consumes from buffer → produce finished products
   - **Critical**: Stretcher buffer check is independent of Injector state (can consume even if Injector is HEATING/REBOOTING)
3. Track all states and statistics

**After 360 days:**
- Calculate total production
- Identify bottlenecks
- Recommend purchases

---

## Part 10: Next Steps

1. **Review Documentation**: Read `MODEL_CHANGES_DOCUMENTATION.md` and `WIP_BUFFER_DOCUMENTATION.md`
2. **Run Migration**: Execute database migration if upgrading from old schema
3. **Enter Data**: Use Streamlit UI to enter your factory data
4. **Test Simulation**: Run small simulation (100 runs) to verify setup
5. **Analyze Results**: Review gap analysis and recommendations
6. **Iterate**: Adjust initial_stock, add machines, etc. based on results

---

## Part 11: Summary

The complete system now includes:

✅ **Tonnage Compatibility**: Moulds can move between compatible machines  
✅ **Machine-Specific Penalties**: Accurate electronic and thermal modeling  
✅ **Mould-Based Thermal Logic**: Penalty follows mould configuration  
✅ **BOM Sequence Processing**: Respects production dependencies  
✅ **WIP Buffer System**: Realistic material flow modeling  
✅ **Material Starvation Detection**: Identifies buffer-related bottlenecks  
✅ **Comprehensive Gap Analysis**: Recommends UPS, Machines, Moulds, or Buffer increases  
✅ **Discrete Cycle Calculation**: Optional cycle_time_seconds for accurate production per step  
✅ **Cost-Effective UPS Recommendations**: Prioritizes UPS when electronic wait dominates downtime  
✅ **Independent Buffer Logic**: Stretcher consumes from buffer regardless of Injector state  
✅ **Factory-Wide Power Events**: Power cuts affect all machines simultaneously  

All systems work together to provide accurate factory capacity simulation over 360 days with 10-minute granularity.

