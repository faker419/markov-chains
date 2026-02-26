# Model Changes Documentation - A to Z

## Overview
This document describes all model changes made to the Stochastic Capacity Simulator to reflect real-world factory operations, including:
- Tonnage compatibility (moulds can "hop" between machines)
- Machine-specific penalty constants
- BOM processing sequences
- Simplified downtime tracking (DowntimeEvent)
- **WIP Buffer (Work-in-Progress) system** for material flow modeling

---

## 1. CRITICAL CHANGES TO MODELS

### 1.1 Machine Model Updates

#### Added Fields:
- **`tonnage`** (Integer): Machine tonnage capacity (e.g., 330T, 210T, 180T)
  - **Purpose**: Enables tonnage-based mould compatibility
  - **Impact**: Moulds can now "hop" between machines of the same tonnage

- **`electronic_wait_minutes`** (Float, default=40.0): Machine-specific electronic reboot time
  - **Purpose**: Different machines have different reboot times (20-60 min range)
  - **Impact**: Simulation uses actual machine constants instead of hardcoded values

- **`thermal_recovery_rate`** (Float, default=0.25): Thermal recovery rate (% per hour)
  - **Purpose**: How fast machine heats up (25%/hr = 4hr cold start)
  - **Impact**: Machine-specific heating characteristics

- **`thermal_decay_rate`** (Float, default=1.0): Thermal decay when power is off
  - **Purpose**: How fast machine cools (1.0 = immediate, <1.0 = gradual)
  - **Impact**: More realistic thermal modeling

#### Removed:
- Nothing removed, only additions

---

### 1.2 Mould Model Updates

#### Added Fields:
- **`tonnage_required`** (Integer): Required machine tonnage for this mould
  - **Purpose**: Mould compatibility is based on tonnage, not specific machine
  - **Impact**: Moulds can be used on any machine with matching tonnage

- **`is_running_preform`** (Boolean, default=False): Whether mould produces preforms
  - **Purpose**: Thermal penalty follows the mould, not the machine type
  - **Impact**: Any injector can produce preforms if the mould is configured for it

#### Removed:
- **`machine_id`** (ForeignKey): REMOVED - Moulds are no longer tied to a single machine
  - **Reason**: In real factory, moulds rotate across machines of compatible tonnage
  - **Replacement**: Many-to-Many relationship via `MachineMould` table

#### New Relationship:
- **`MachineMould`** (Many-to-Many): Links machines to compatible moulds
  - **Logic**: Machine.tonnage == Mould.tonnage_required

---

### 1.3 MachineType Enum Changes

#### Removed:
- `PREFORM_INJECTOR`
- `DIRECT_INJECTOR`

#### Kept:
- `INJECTOR` (unified type)
- `STRETCHER`
- `BLOW`

#### Rationale:
- All injectors can produce preforms; the distinction is in the **mould configuration**
- Thermal penalty is determined by `Mould.is_running_preform`, not machine type
- Simplifies machine management: buy an "Injector", configure it with a mould

---

### 1.4 BOM Model Updates

#### Added Fields:
- **`sequence_order`** (Integer): Processing sequence (1 = first step, 2 = second step, etc.)
  - **Purpose**: Enforces processing order (e.g., preform must be created before stretching)
  - **Impact**: Simulation respects production sequence dependencies

#### Example:
```
Bottle Production:
  Step 1: Preform Injection (sequence_order=1) → produces "preform" component
  Step 2: Direct Injection (sequence_order=2) → produces "cap" component  
  Step 3: Stretching (sequence_order=3) → processes "preform" into "bottle"
```

---

### 1.5 ProductionHistory vs DowntimeEvent

#### New Model: `DowntimeEvent`
- **Purpose**: Simplified downtime tracking for Markov Chain learning
- **Fields**:
  - `start_time`: When downtime started
  - `end_time`: When downtime ended (NULL if ongoing)
  - `duration_minutes`: Total duration
  - `reason`: e.g., "power_outage", "maintenance", "thermal_recovery"

#### Kept: `ProductionHistory`
- **Status**: Kept for backward compatibility
- **Usage**: System prefers `DowntimeEvent` but falls back to `ProductionHistory`

#### Rationale:
- Markov Chain simulation doesn't need thousands of 10-minute heartbeat records
- Downtime events are more efficient and easier to analyze
- Faster simulation performance

---

### 1.6 New Model: GapAnalysis

#### Purpose:
Store gap analysis results and purchase recommendations from simulations.

#### Fields:
- `p10_production`: 10th percentile production (pessimistic scenario)
- `demand`: Target demand
- `shortfall`: Production shortfall
- `avg_electronic_wait_minutes`: Average electronic wait time
- `avg_thermal_wait_minutes`: Average thermal wait time
- `avg_downtime_minutes`: Average downtime
- `recommended_ups_count`: Number of UPS units recommended
- `recommended_machines_count`: Number of machines recommended
- `recommended_moulds_count`: Number of moulds recommended
- `recommendation_details`: JSON or text with detailed recommendations

---

## 2. CODE UPDATES REQUIRED

### 2.1 Machine Class (`machine.py`)

#### Changes:
1. **Constructor**: Now uses cycle_time_seconds instead of max_capacity_per_hour
   ```python
   def __init__(self, machine_id, name, machine_type, has_ups, cycle_time_seconds,
                electronic_wait_minutes=40.0, thermal_recovery_rate=0.25, thermal_decay_rate=1.0)
   ```

2. **Mould Configuration**: Added `set_mould(mould_id, is_preform)` method
   - Sets current mould and whether it produces preforms
   - Thermal penalty logic now checks `current_mould_is_preform` instead of machine type

3. **Thermal Logic**: Updated to use machine-specific constants
   - `thermal_recovery_rate` from machine model (not hardcoded)
   - `thermal_decay_rate` for gradual cooling
   - `electronic_wait_minutes` for reboot time

4. **State Machine**: Updated `_needs_thermal_recovery()` and `_needs_electronic_reboot()`
   - Checks `current_mould_is_preform` instead of `MachineType.PREFORM_INJECTOR`
   - Uses `MachineType.INJECTOR` (unified type)

---

### 2.2 Simulation Class (`simulation.py`)

#### Changes:
1. **Machine Loading**: 
   - Loads machines with tonnage and penalty constants
   - Finds compatible moulds by tonnage (not by machine_id)
   - Sets mould configuration on each machine simulator

2. **BOM Processing**:
   - Orders BOM entries by `sequence_order`
   - Processes components in sequence (Step 1 must complete before Step 2)
   - Respects component dependencies

3. **Mould Compatibility**:
   - Uses `MachineMould` table to find compatible moulds
   - Moulds can "hop" between machines of same tonnage
   - Simulation can reassign moulds if a machine goes down

4. **Power Event Learning**:
   - Prefers `DowntimeEvent` over `ProductionHistory`
   - Falls back to `ProductionHistory` for backward compatibility

---

### 2.3 Data Management (`data_management.py`)

#### Updates Needed:
1. **Mould Management**:
   - Remove `machine_id` field from form
   - Add `tonnage_required` field
   - Add `is_running_preform` checkbox
   - Add mould-to-machine assignment interface (Many-to-Many)

2. **Machine Management**:
   - Add `tonnage` field
   - Add `electronic_wait_minutes` field
   - Add `thermal_recovery_rate` field
   - Add `thermal_decay_rate` field

3. **BOM Management**:
   - Add `sequence_order` field
   - Enforce sequence ordering in UI

---

## 3. MIGRATION STRATEGY

### 3.1 Database Migration Steps

1. **Add new columns to existing tables**:
   ```sql
   ALTER TABLE machines ADD COLUMN tonnage INTEGER;
   ALTER TABLE machines ADD COLUMN electronic_wait_minutes FLOAT DEFAULT 40.0;
   ALTER TABLE machines ADD COLUMN thermal_recovery_rate FLOAT DEFAULT 0.25;
   ALTER TABLE machines ADD COLUMN thermal_decay_rate FLOAT DEFAULT 1.0;
   
   ALTER TABLE moulds ADD COLUMN tonnage_required INTEGER;
   ALTER TABLE moulds ADD COLUMN is_running_preform BOOLEAN DEFAULT FALSE;
   ALTER TABLE bom ADD COLUMN sequence_order INTEGER;
   ```

2. **Create new tables**:
   ```sql
   CREATE TABLE machine_moulds (
       id SERIAL PRIMARY KEY,
       machine_id INTEGER REFERENCES machines(id),
       mould_id INTEGER REFERENCES moulds(id),
       created_at TIMESTAMP DEFAULT NOW()
   );
   
   CREATE TABLE downtime_events (
       id SERIAL PRIMARY KEY,
       machine_id INTEGER REFERENCES machines(id),
       start_time TIMESTAMP NOT NULL,
       end_time TIMESTAMP,
       duration_minutes FLOAT NOT NULL,
       reason VARCHAR(100),
       created_at TIMESTAMP DEFAULT NOW()
   );
   
   CREATE TABLE gap_analysis (
       id SERIAL PRIMARY KEY,
       config_id INTEGER REFERENCES simulation_config(id),
       p10_production FLOAT NOT NULL,
       demand FLOAT NOT NULL,
       shortfall FLOAT NOT NULL,
       avg_electronic_wait_minutes FLOAT DEFAULT 0.0,
       avg_thermal_wait_minutes FLOAT DEFAULT 0.0,
       avg_downtime_minutes FLOAT DEFAULT 0.0,
       recommended_ups_count INTEGER DEFAULT 0,
       recommended_machines_count INTEGER DEFAULT 0,
       recommended_moulds_count INTEGER DEFAULT 0,
       recommendation_details VARCHAR(1000),
       created_at TIMESTAMP DEFAULT NOW()
   );
   ```

3. **Migrate existing data**:
   ```sql
   -- Set default tonnage for existing machines (update based on your data)
   UPDATE machines SET tonnage = 330 WHERE machine_type = 'injector';
   
   -- Migrate mould-machine relationships to MachineMould
   INSERT INTO machine_moulds (machine_id, mould_id)
   SELECT machine_id, id FROM moulds WHERE machine_id IS NOT NULL;
   
   -- Set tonnage_required based on old machine_id
   UPDATE moulds m
   SET tonnage_required = (SELECT tonnage FROM machines WHERE id = m.machine_id)
   WHERE machine_id IS NOT NULL;
   
   -- Set is_running_preform based on component associations
   UPDATE moulds m
   SET is_running_preform = TRUE
   WHERE id IN (
       SELECT cm.mould_id 
       FROM component_moulds cm
       JOIN components c ON cm.component_id = c.id
       WHERE c.name LIKE '%preform%'
   );
   ```

4. **Remove old foreign key** (after migration):
   ```sql
   ALTER TABLE moulds DROP COLUMN machine_id;
   ```

5. **Update MachineType enum**:
   ```sql
   -- This requires application-level changes, not SQL
   -- Update all references from PREFORM_INJECTOR/DIRECT_INJECTOR to INJECTOR
   ```

---

## 4. TESTING CHECKLIST

### 4.1 Model Validation
- [ ] Machines can be created with tonnage and penalty constants
- [ ] Moulds can be created with tonnage_required (no machine_id)
- [ ] MachineMould relationships can be created
- [ ] BOM entries can be created with sequence_order
- [ ] DowntimeEvent can be created and queried

### 4.2 Simulation Logic
- [ ] Machines load with correct penalty constants
- [ ] Moulds are assigned to machines by tonnage compatibility
- [ ] Thermal penalty applies only when mould.is_running_preform = True
- [ ] BOM processing respects sequence_order
- [ ] Moulds can be reassigned if machine goes down

### 4.3 UI Updates
- [ ] Machine form includes tonnage and penalty fields
- [ ] Mould form includes tonnage_required and is_running_preform
- [ ] Mould-to-machine assignment interface works
- [ ] BOM form includes sequence_order
- [ ] Product selection uses yearly_demand

---

## 5. KEY CONCEPTS

### 5.1 Tonnage Compatibility
- **Problem**: A 330T mould cannot fit on a 180T machine
- **Solution**: Moulds specify `tonnage_required`, machines specify `tonnage`
- **Benefit**: Moulds can "hop" between machines of same tonnage
- **Example**: If Machine A (330T) goes down, mould can move to Machine B (330T)

### 5.2 Mould-Based Thermal Penalty
- **Problem**: Thermal penalty should follow the mould, not the machine
- **Solution**: `Mould.is_running_preform` determines thermal penalty
- **Benefit**: Any injector can produce preforms; penalty is configuration-dependent
- **Example**: Same injector machine can produce preforms (with penalty) or caps (no penalty) depending on mould

### 5.3 BOM Processing Sequence
- **Problem**: Production must follow sequence (preform → stretch → bottle)
- **Solution**: `BOM.sequence_order` enforces processing order
- **Benefit**: Simulation respects real-world production dependencies
- **Example**: If Step 1 (preform injection) fails, Step 2 (stretching) has nothing to process

### 5.4 Simplified Downtime Tracking
- **Problem**: Thousands of 10-minute records are inefficient for Markov Chain
- **Solution**: `DowntimeEvent` table stores start/end/duration
- **Benefit**: Faster simulation, easier pattern learning
- **Example**: One record: "Machine 1, power outage, 45 minutes" vs 4.5 records of 10-minute periods

---

## 6. BACKWARD COMPATIBILITY

### 6.1 What Still Works
- `ProductionHistory` table (kept for compatibility)
- Existing simulation results
- Existing machine/mould data (with migration)

### 6.2 What Needs Updates
- All code referencing `MachineType.PREFORM_INJECTOR` or `MachineType.DIRECT_INJECTOR`
- All code using `Mould.machine_id` directly
- All code assuming hardcoded penalty constants

---

## 7. NEXT STEPS

1. **Run Database Migration**: Execute SQL scripts to update schema
2. **Update Code**: Fix all references to old model structure
3. **Update UI**: Add new fields to Streamlit forms
4. **Test Simulation**: Verify tonnage compatibility and sequence processing
5. **Migrate Data**: Convert existing data to new structure
6. **Documentation**: Update user documentation with new concepts

---

## 8. QUESTIONS FOR REVIEW

1. **Tonnage Values**: What are the actual tonnage values in your factory? (330T, 210T, 180T confirmed?)
2. **Penalty Constants**: What are the actual electronic_wait_minutes, thermal_recovery_rate, and thermal_decay_rate for each machine type?
3. **Mould Rotation**: How often do moulds rotate between machines? Should simulation model this?
4. **Sequence Logic**: Are there any parallel processing steps, or is it strictly sequential?
5. **Downtime Events**: Do you have historical downtime event data, or only ProductionHistory records?

---

## 9. FILES MODIFIED

- `models.py`: All model changes
- `machine.py`: Updated to use machine-specific constants and mould configuration
- `simulation.py`: Updated to handle tonnage compatibility and BOM sequence
- `data_management.py`: Needs updates for new fields (TODO)
- `streamlit_app.py`: Needs updates for new fields (TODO)
- `database.py`: May need sample data updates (TODO)

---

## 10. SUMMARY

The model changes reflect real-world factory operations:
- **Tonnage compatibility** enables mould flexibility
- **Machine-specific penalties** provide accurate simulation
- **Mould-based thermal penalty** reflects actual operations
- **BOM sequence** enforces production dependencies
- **Simplified downtime tracking** improves performance

All changes maintain backward compatibility where possible, with clear migration paths for existing data.

