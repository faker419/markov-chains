# WIP Buffer (Work-in-Progress) Implementation Documentation

## Overview
The WIP buffer system adds realistic material flow modeling to the simulation. Without it, stretchers would erroneously stop the moment an injector goes down for a brief power flicker. In reality, factories have bins of intermediate components (like preforms) sitting next to downstream machines.

---

## 1. Core Concept

### The Problem
- **Without WIP Buffer**: Stretcher stops immediately when injector goes down (even for 5 minutes)
- **With WIP Buffer**: Stretcher continues working from the buffer until it's empty

### The Solution
- **Accumulator**: Injectors (producers) add components to WIP buffer when running
- **Decumulator**: Stretchers (consumers) drain components from WIP buffer when running
- **Buffer Constraint**: If buffer is empty, stretcher enters `IDLE_WAITING_FOR_MATERIAL` state

---

## 2. Model Changes

### 2.1 Component Model
**Added Fields:**
- `is_intermediate` (Boolean): Marks components that use WIP buffers (e.g., preforms)
- `initial_stock` (Float): Starting WIP buffer level at Day 0 of simulation

**Example:**
```python
Component(
    name="preform",
    is_intermediate=True,  # This goes in WIP buffer
    initial_stock=10000.0   # Start with 10,000 preforms in buffer
)
```

### 2.2 MachineState Enum
**Added State:**
- `IDLE_WAITING_FOR_MATERIAL`: Machine is powered and warm, but waiting for WIP buffer to refill

**State Machine Flow:**
```
RUNNING → (buffer empty) → IDLE_WAITING_FOR_MATERIAL → (buffer refilled) → RUNNING
```

### 2.3 SimulationResult Model
**Added Field:**
- `material_starvation_minutes`: Time spent in `IDLE_WAITING_FOR_MATERIAL` state

---

## 3. Simulation Logic

### 3.1 WIP Buffer Initialization
```python
# At simulation start, initialize WIP buffers from Component.initial_stock
components = session.query(Component).filter_by(is_intermediate=True).all()
for component in components:
    component_inventory[component.name] = component.initial_stock
```

### 3.2 Producer Logic (Injectors)
**Every 10-minute step when injector is RUNNING:**
1. Machine produces X units
2. Find which component this mould produces (via ComponentMould)
3. Add X units to WIP buffer: `component_inventory[component_name] += X`

**Code:**
```python
if production > 0 and machine.machine_type == MachineType.INJECTOR:
    produced_component = self._get_produced_component_for_machine(machine_id)
    if produced_component:
        self.component_inventory[produced_component] += production
```

### 3.3 Consumer Logic (Stretchers)
**Every 10-minute step:**
1. Check WIP buffer level for required component
2. If buffer > 0: Machine can run, consume from buffer
3. If buffer = 0: Machine enters `IDLE_WAITING_FOR_MATERIAL` state

**Code:**
```python
# Check material availability
if machine.machine_type == MachineType.STRETCHER:
    required_component = self._get_required_component_for_machine(machine_id)
    material_available = self.component_inventory.get(required_component, 0.0) > 0.0
    
    if not material_available:
        machine.state = MachineState.IDLE_WAITING_FOR_MATERIAL
```

**When stretcher runs:**
```python
# Consume from WIP buffer
available_stock = self.component_inventory.get(required_component, 0.0)
can_produce = min(available_stock, stretcher_capacity)
self.component_inventory[required_component] -= can_produce
```

---

## 4. Machine State Updates

### 4.1 Machine.step() Method
**Updated Signature:**
```python
def step(self, power_on, mould_cavitation=1, material_available=True):
```

**New Logic:**
1. Check if machine is a consumer (stretcher)
2. If consumer and `material_available=False`:
   - Enter `IDLE_WAITING_FOR_MATERIAL` state
   - Count starvation time
   - Return 0 production
3. If consumer and `material_available=True` and state is `IDLE_WAITING_FOR_MATERIAL`:
   - Resume to `RUNNING` state

### 4.2 Statistics Tracking
**Added:**
- `total_material_starvation_minutes`: Tracks time spent waiting for material

---

## 5. Gap Analysis Updates

### 5.1 New Bottleneck Type
**Material Starvation Bottleneck:**
- Detected when `avg_material_starvation_minutes` is highest
- Recommendation: Increase `initial_stock` or add more producer machines

**Priority Logic:**
1. Material Starvation (highest priority if present)
2. Electronic Wait
3. Thermal Wait
4. Physical Bottleneck

### 5.2 Analysis Output
```python
{
    'avg_material_starvation_minutes': 1250.5,
    'recommendations': [
        {
            'type': 'WIP_BUFFER',
            'priority': 'high',
            'reason': 'Material starvation time is 1250.5 minutes. WIP buffers are running empty.',
            'estimated_impact': 'Increase initial_stock for intermediate components or add more producer machines'
        }
    ]
}
```

---

## 6. UI Updates

### 6.1 Component Management Form
**Added Fields:**
- Checkbox: "Is Intermediate Component (WIP Buffer)"
- Number Input: "Initial Stock (Day 0)" (shown only if intermediate)

**Display:**
- Table shows "Is WIP" and "Initial Stock" columns

---

## 7. Example Scenario

### Scenario: 5-Minute Power Flicker

**Without WIP Buffer:**
1. Injector goes down (5 minutes)
2. Stretcher immediately stops (no preforms available)
3. Total downtime: 5 minutes + recovery time

**With WIP Buffer (initial_stock=1000):**
1. Injector goes down (5 minutes)
2. Stretcher continues running from buffer
3. Buffer drains: 1000 → 950 → 900 → ... (assuming 10 units/minute consumption)
4. If buffer lasts > 5 minutes: No downtime
5. If buffer runs out: Stretcher enters `IDLE_WAITING_FOR_MATERIAL`

**Calculation:**
- Stretcher capacity: 600 units/hour = 10 units/10-minute step
- Buffer duration: 1000 units / 10 units/step = 100 steps = 1000 minutes = 16.7 hours
- Result: Buffer easily covers 5-minute flicker

---

## 8. Configuration Guidelines

### 8.1 Setting Initial Stock
**Rule of Thumb:**
- `initial_stock` should cover at least 2-4 hours of downstream consumption
- Formula: `initial_stock = (downstream_rate * safety_hours)`

**Example:**
- Stretcher rate: 600 units/hour
- Safety buffer: 4 hours
- `initial_stock = 600 * 4 = 2400 units`

### 8.2 Identifying Intermediate Components
**Mark as Intermediate:**
- Components that are produced by one machine and consumed by another
- Components that are stored in physical bins/buffers
- Examples: Preforms, semi-finished parts

**Do NOT mark as Intermediate:**
- Final products (bottles)
- Components that go directly to assembly (caps, if assembled immediately)

---

## 9. Testing Checklist

- [ ] WIP buffer initializes from `Component.initial_stock`
- [ ] Injectors add to WIP buffer when running
- [ ] Stretchers consume from WIP buffer when running
- [ ] Stretchers enter `IDLE_WAITING_FOR_MATERIAL` when buffer is empty
- [ ] Stretchers resume when buffer is refilled
- [ ] Material starvation time is tracked correctly
- [ ] Gap analysis detects material starvation bottleneck
- [ ] UI allows setting `is_intermediate` and `initial_stock`

---

## 10. Key Benefits

1. **Realistic Modeling**: Reflects actual factory operations with material buffers
2. **Reduced False Positives**: Short power flickers don't stop entire production line
3. **Better Gap Analysis**: Identifies when WIP buffers are insufficient
4. **Safety Stock Planning**: Helps determine optimal buffer sizes
5. **Bottleneck Identification**: Distinguishes between machine downtime and material starvation

---

## 11. Summary

The WIP buffer system adds a critical layer of realism to the simulation:

- **Producers** (Injectors) fill buffers
- **Consumers** (Stretchers) drain buffers
- **Buffer empty** = Material starvation downtime
- **Initial stock** = Safety buffer for short disruptions
- **Gap analysis** = Recommends buffer size or more producers

This ensures the simulation accurately models the "messy reality" of factory operations where material buffers provide resilience against short-term disruptions.

