"""
Event-driven simulation engine using heapq priority queue.

This replaces the fixed 10-minute step simulation with a discrete event simulation
where the clock jumps to the next event timestamp.
"""
import random
import heapq
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from models import (
    Machine, Mould, DowntimeEvent, SimulationConfig,
    MachineType, MachineState, MachineMould, ComponentMould,
    Component, ComponentProcess, ComponentDemand, MouldInventory, MouldAssignment,
    ProcessType
)
from datetime import datetime
from machine import Machine as MachineSimulator
from simulation_events import SimulationEvent, EventType, EventQueue
from simulation import PowerEventGenerator
from changeover import changeover_duration, get_changeover_description


class EventDrivenSimulation:
    """
    Event-driven simulation engine using priority queue (heapq).
    
    Events are processed in chronological order. Production is calculated
    based on elapsed time between events, not fixed time steps.
    """
    
    def __init__(self, session: Session, config: SimulationConfig, warm_start: bool = True, power_params: dict = None):
        """
        Initialize event-driven simulation.

        Args:
            session: SQLAlchemy session
            config: SimulationConfig object
            warm_start: If True, machines start at preheat_target_temp; False = cold start (0°C)
            power_params: Optional overrides for PowerEventGenerator (probability_of_failure, default_outage_duration_minutes, etc.)
        """
        self.session = session
        self.config = config
        self.warm_start = warm_start
        self.power_params = power_params or {}
        
        # Simulation time tracking
        self.current_time = 0.0  # Minutes from simulation start
        self.simulation_duration_minutes = config.simulation_days * 24 * 60
        
        # Event queue
        self.event_queue = EventQueue()
        
        # Load machines and create simulators
        self.machines_db = self.session.query(Machine).all()
        self.machines = {}
        self.machine_moulds = {}  # Maps machine_id to (mould_id, cavitation)
        
        for machine_db in self.machines_db:
            simulator = MachineSimulator(
                machine_db.id,
                machine_db.name,
                machine_db.machine_type,
                machine_db.cycle_time_seconds,
                electronic_wait_minutes=machine_db.electronic_wait_minutes,
                requires_heating=machine_db.requires_heating,
                preheat_target_temp=machine_db.preheat_target_temp,
                heat_rate=machine_db.heat_rate,
                decay_rate=machine_db.decay_rate,
                warm_start=warm_start
            )
            self.machines[machine_db.id] = simulator
            
            # Use MouldAssignment (ground truth) instead of auto-assigning
            # This respects what's actually mounted in the factory
            active_assignment = self.session.query(MouldAssignment).filter_by(
                machine_id=machine_db.id, is_active=True
            ).first()
            
            if active_assignment:
                # Use the assigned mould (ground truth)
                assigned_mould = self.session.query(Mould).filter_by(id=active_assignment.mould_id).first()
                if assigned_mould:
                    self.machine_moulds[machine_db.id] = (assigned_mould.id, assigned_mould.cavitation)
                    simulator.set_mould(assigned_mould.id)
                else:
                    self.machine_moulds[machine_db.id] = (None, 1)
            else:
                # Fallback: if no assignment exists, find compatible moulds
                compatible_moulds = self.session.query(Mould).join(MachineMould).filter(
                    MachineMould.machine_id == machine_db.id
                ).all()
                
                if compatible_moulds:
                    best_mould = max(compatible_moulds, key=lambda m: m.cavitation)
                    self.machine_moulds[machine_db.id] = (best_mould.id, best_mould.cavitation)
                    simulator.set_mould(best_mould.id)
                else:
                    self.machine_moulds[machine_db.id] = (None, 1)
        
        # Load component demands and process flows
        self.component_demands = {}
        self.component_processes = {}
        
        component_demands_db = self.session.query(ComponentDemand).filter_by(
            config_id=config.id
        ).all()
        for cd in component_demands_db:
            self.component_demands[cd.component_id] = cd.demand
        
        for component_id in self.component_demands.keys():
            process = self.session.query(ComponentProcess).filter_by(component_id=component_id).first()
            if process:
                self.component_processes[component_id] = process
        
        # Cache Component (id -> Component) to avoid thousands of DB queries per run in the event loop
        self._component_by_id = {c.id: c for c in self.session.query(Component).all()}
        self._mould_by_id = {m.id: m for m in self.session.query(Mould).all()}
        
        # Assign moulds from process flows for demanded components so production is credited.
        # (MouldAssignment above may assign moulds that don't match any demanded process,
        # which would make _get_produced_component_for_machine return None and yield 0 production.)
        self._assign_moulds_from_process_flows()
        
        # Power event generator
        self.power_generator = PowerEventGenerator(session, **self.power_params)
        self.power_on = True
        self.next_power_check_time = 0.0
        self.power_outage_end_time = None
        
        # Production tracking with WIP buffers
        self.component_inventory = {}
        for component in self._component_by_id.values():
            if component.is_intermediate:
                self.component_inventory[component.name] = component.initial_stock
        
        self.finished_product_count = 0.0
        
        # Track last production update time per machine
        self.last_production_update = {machine_id: 0.0 for machine_id in self.machines.keys()}
        
        # Track current mould assignments for changeover logic
        self.current_mould_assignments = {}  # machine_id -> mould_id
        for machine_id, (mould_id, _) in self.machine_moulds.items():
            self.current_mould_assignments[machine_id] = mould_id
        
        # Track machines in changeover state
        self.machines_in_changeover = set()  # Set of machine_ids currently in changeover
    
    def _assign_moulds_from_process_flows(self):
        """Assign moulds to machines based on component process flows."""
        mould_availability = {}
        for inv in self.session.query(MouldInventory).all():
            mould_availability[inv.mould_id] = (inv.quantity_available, inv.quantity_damaged)
        
        active_assignments = {}
        
        for component_id, process in self.component_processes.items():
            if process.process_type == ProcessType.DIRECT_BLOW:
                if process.blow_mould_id:
                    self._assign_mould_to_machine(
                        process.blow_mould_id, MachineType.BLOW,
                        mould_availability, active_assignments
                    )
            elif process.process_type == ProcessType.DIRECT_INJECTION:
                if process.injection_mould_id:
                    self._assign_mould_to_machine(
                        process.injection_mould_id, MachineType.INJECTOR,
                        mould_availability, active_assignments
                    )
            elif process.process_type == ProcessType.INJECTION_STRETCH:
                if process.injection_mould_id:
                    self._assign_mould_to_machine(
                        process.injection_mould_id, MachineType.INJECTOR,
                        mould_availability, active_assignments
                    )
                if process.stretch_mould_id:
                    self._assign_mould_to_machine(
                        process.stretch_mould_id, MachineType.STRETCHER,
                        mould_availability, active_assignments
                    )
        
        for machine_id, mould_id in active_assignments.items():
            mould = self._mould_by_id.get(mould_id)
            if mould:
                self.machine_moulds[machine_id] = (mould_id, mould.cavitation)
                simulator = self.machines.get(machine_id)
                if simulator:
                    simulator.set_mould(mould_id)
    
    def _assign_mould_to_machine(self, mould_id, machine_type, mould_availability, active_assignments):
        """Assign a mould to an available machine of the specified type."""
        mould = self._mould_by_id.get(mould_id)
        if not mould:
            return
        
        # Skip only if we have explicit inventory and it's zero (MouldInventory row with 0).
        # If MouldInventory is empty or mould not listed, allow assignment so sim can produce.
        available, _ = mould_availability.get(mould_id, (1, 0))
        if available <= 0:
            return

        compatible_machine_ids = [
            mm.machine_id for mm in self.session.query(MachineMould).filter_by(mould_id=mould_id).all()
        ]
        
        for machine_id, simulator in self.machines.items():
            if (simulator.machine_type == machine_type and 
                machine_id not in active_assignments and
                machine_id in compatible_machine_ids):
                active_assignments[machine_id] = mould_id
                return
    
    def _get_produced_component_for_machine(self, machine_id):
        """Get the component name that this machine produces."""
        mould_id, _ = self.machine_moulds.get(machine_id, (None, 1))
        if not mould_id:
            return None
        
        machine = self.machines.get(machine_id)
        if not machine:
            return None
        
        for component_id, process in self.component_processes.items():
            if (machine.machine_type == MachineType.INJECTOR and 
                process.injection_mould_id == mould_id):
                if process.process_type == ProcessType.INJECTION_STRETCH:
                    if process.allowed_preform_ids:
                        try:
                            import json
                            preform_ids = json.loads(process.allowed_preform_ids)
                            if preform_ids:
                                preform = self._component_by_id.get(preform_ids[0])
                                if preform and preform.is_intermediate:
                                    return preform.name
                        except:
                            pass
                elif process.process_type == ProcessType.DIRECT_INJECTION:
                    component = self._component_by_id.get(component_id)
                    if component:
                        return component.name
            elif (machine.machine_type == MachineType.BLOW and 
                  process.blow_mould_id == mould_id):
                component = self._component_by_id.get(component_id)
                if component:
                    return component.name
        
        return None
    
    def schedule_changeover(self, machine_id: int, to_mould_id: int, start_time: float = None):
        """
        Schedule a mould changeover for a machine.
        
        Args:
            machine_id: Machine to perform changeover on
            to_mould_id: Mould to switch to
            start_time: When to start changeover (defaults to current_time)
        
        Returns:
            Duration in minutes (for reference)
        """
        if start_time is None:
            start_time = self.current_time
        
        from_mould_id = self.current_mould_assignments.get(machine_id)
        from_mould = self._mould_by_id.get(from_mould_id) if from_mould_id else None
        to_mould = self._mould_by_id.get(to_mould_id)
        
        if not to_mould:
            return 0
        
        # Calculate duration
        duration_minutes = changeover_duration(from_mould, to_mould, start_time)
        
        # Schedule changeover start event
        self.event_queue.push(SimulationEvent(
            timestamp=start_time,
            event_type=EventType.CHANGEOVER_START,
            machine_id=machine_id,
            data={
                'from_mould_id': from_mould_id,
                'to_mould_id': to_mould_id
            }
        ))
        
        return duration_minutes
    
    def _get_required_component_for_machine(self, machine_id):
        """Get the component name that this machine requires."""
        machine = self.machines.get(machine_id)
        if not machine or machine.machine_type != MachineType.STRETCHER:
            return None
        
        mould_id, _ = self.machine_moulds.get(machine_id, (None, 1))
        if not mould_id:
            return None
        
        for component_id, process in self.component_processes.items():
            if (process.process_type == ProcessType.INJECTION_STRETCH and 
                process.stretch_mould_id == mould_id):
                if process.allowed_preform_ids:
                    try:
                        import json
                        preform_ids = json.loads(process.allowed_preform_ids)
                        if preform_ids:
                            preform = self._component_by_id.get(preform_ids[0])
                            if preform and preform.is_intermediate:
                                return preform.name
                    except:
                        pass
        
        return None
    
    def _calculate_production(self, machine_id, elapsed_minutes):
        """
        Calculate production for a machine over elapsed time.
        
        Args:
            machine_id: Machine ID
            elapsed_minutes: Time elapsed since last update
        
        Returns:
            production_count: Units produced
        """
        machine = self.machines.get(machine_id)
        if not machine:
            return 0.0
        
        if machine.state != MachineState.RUNNING:
            return 0.0
        
        _, mould_cavitation = self.machine_moulds.get(machine_id, (None, 1))
        
        # Calculate production based on cycle time and elapsed time
        cycles_per_minute = 60.0 / machine.cycle_time_seconds if machine.cycle_time_seconds > 0 else 0.0
        production = cycles_per_minute * mould_cavitation * elapsed_minutes
        
        return production
    
    def _update_machine_state(self, machine_id, elapsed_minutes):
        """
        Update machine state over elapsed time.
        
        This handles thermal changes, state transitions, etc.
        """
        machine = self.machines.get(machine_id)
        if not machine:
            return
        
        if not self.power_on:
            # Power is off - handle power loss
            if machine.requires_heating:
                machine.current_temp = max(0.0, machine.current_temp - (machine.decay_rate * elapsed_minutes))
            if machine.state != MachineState.DOWN:
                machine.state = MachineState.DOWN
                machine.electronic_reboot_timer_minutes = 0.0
            return
        
        # Power is on - process state transitions
        if machine.state == MachineState.DOWN:
            # Start reboot
            machine.state = MachineState.REBOOTING
            machine.electronic_reboot_timer_minutes = 0.0
            # Schedule reboot complete event
            reboot_complete_time = self.current_time + machine.electronic_wait_minutes
            self.event_queue.push(SimulationEvent(
                timestamp=reboot_complete_time,
                event_type=EventType.REBOOT_COMPLETE,
                machine_id=machine_id
            ))
        
        elif machine.state == MachineState.REBOOTING:
            # Reboot and heating run concurrently; machine is ready when the longer of the two finishes
            old_reboot_timer = machine.electronic_reboot_timer_minutes
            machine.electronic_reboot_timer_minutes = min(
                machine.electronic_wait_minutes,
                machine.electronic_reboot_timer_minutes + elapsed_minutes
            )
            # Count only actual time spent in reboot phase toward electronic wait
            if machine.electronic_reboot_timer_minutes >= machine.electronic_wait_minutes:
                time_in_reboot_this_step = machine.electronic_wait_minutes - old_reboot_timer
            else:
                time_in_reboot_this_step = elapsed_minutes
            machine.total_electronic_wait_minutes += time_in_reboot_this_step
            if machine._needs_thermal_recovery() and machine.requires_heating and machine.heat_rate > 0:
                machine.current_temp = min(
                    machine.preheat_target_temp,
                    machine.current_temp + (machine.heat_rate * elapsed_minutes)
                )
                machine.total_thermal_wait_minutes += elapsed_minutes
            reboot_done = machine.electronic_reboot_timer_minutes >= machine.electronic_wait_minutes
            heating_done = not machine._needs_thermal_recovery()
            if reboot_done and heating_done:
                machine.state = MachineState.RUNNING
                machine.electronic_reboot_timer_minutes = 0.0
        
        elif machine.state == MachineState.HEATING:
            machine.current_temp = min(
                machine.preheat_target_temp,
                machine.current_temp + (machine.heat_rate * elapsed_minutes)
            )
            machine.total_thermal_wait_minutes += elapsed_minutes
            if machine.current_temp >= machine.preheat_target_temp:
                machine.state = MachineState.RUNNING
                # Schedule preheat complete event (already complete, but for consistency)
                self.event_queue.push(SimulationEvent(
                    timestamp=self.current_time,
                    event_type=EventType.PREHEAT_COMPLETE,
                    machine_id=machine_id
                ))
        
        elif machine.state == MachineState.RUNNING:
            # Check material availability for consumer machines (no event scheduling - we wake stretchers when buffer is updated below)
            if machine.machine_type == MachineType.STRETCHER:
                required_component = self._get_required_component_for_machine(machine_id)
                if required_component:
                    available = self.component_inventory.get(required_component, 0.0) > 0.0
                    if not available:
                        machine.state = MachineState.IDLE_WAITING_FOR_MATERIAL
        
        elif machine.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
            # Check if material is now available
            required_component = self._get_required_component_for_machine(machine_id)
            if required_component:
                available = self.component_inventory.get(required_component, 0.0) > 0.0
                if available:
                    machine.state = MachineState.RUNNING
                else:
                    machine.total_material_starvation_minutes += elapsed_minutes
                    machine.total_downtime_minutes += elapsed_minutes
    
    def _apply_production_credit_only_for_demand(self, elapsed_minutes: float):
        """Apply production and credit machine.total_production only when it contributes to demanded components."""
        for machine_id, machine in self.machines.items():
            if machine_id in self.machines_in_changeover or machine.state != MachineState.RUNNING:
                continue
            production = self._calculate_production(machine_id, elapsed_minutes)
            if machine.machine_type == MachineType.INJECTOR or machine.machine_type == MachineType.BLOW:
                produced_component = self._get_produced_component_for_machine(machine_id)
                if produced_component and production > 0:
                    self.component_inventory[produced_component] = (
                        self.component_inventory.get(produced_component, 0.0) + production
                    )
                    machine.total_production += production
        for machine_id, machine in self.machines.items():
            if machine.machine_type != MachineType.STRETCHER or machine.state != MachineState.RUNNING:
                continue
            _, mould_cavitation = self.machine_moulds.get(machine_id, (None, 1))
            required_component = self._get_required_component_for_machine(machine_id)
            if not required_component:
                continue
            available_stock = self.component_inventory.get(required_component, 0.0)
            if available_stock <= 0:
                continue
            cycles_per_minute = 60.0 / machine.cycle_time_seconds if machine.cycle_time_seconds > 0 else 0.0
            capacity = cycles_per_minute * mould_cavitation * elapsed_minutes
            can_produce = min(available_stock, capacity)
            self.component_inventory[required_component] = max(0.0, available_stock - can_produce)
            mould_id, _ = self.machine_moulds.get(machine_id, (None, 1))
            if mould_id:
                for component_id, process in self.component_processes.items():
                    if (process.process_type == ProcessType.INJECTION_STRETCH and
                            process.stretch_mould_id == mould_id):
                        component = self._component_by_id.get(component_id)
                        if component:
                            self.component_inventory[component.name] = (
                                self.component_inventory.get(component.name, 0.0) + can_produce
                            )
                            self.finished_product_count += can_produce
                            machine.total_production += can_produce
                        break
    
    def _process_event(self, event: SimulationEvent):
        """Process a single event."""
        elapsed_minutes = event.timestamp - self.current_time
        
        # Update all machines up to current time (before processing the event)
        if elapsed_minutes > 0:
            for machine_id in self.machines.keys():
                self._update_machine_state(machine_id, elapsed_minutes)
            
            # Calculate production for all running machines over elapsed time
            for machine_id, machine in self.machines.items():
                # Skip machines in changeover
                if machine_id in self.machines_in_changeover:
                    continue
                    
                if machine.state == MachineState.RUNNING:
                    production = self._calculate_production(machine_id, elapsed_minutes)
                    # Only credit production that contributes to demanded components (so Machine Performance matches reality)
                    if machine.machine_type == MachineType.INJECTOR or machine.machine_type == MachineType.BLOW:
                        produced_component = self._get_produced_component_for_machine(machine_id)
                        if produced_component and production > 0:
                            self.component_inventory[produced_component] = (
                                self.component_inventory.get(produced_component, 0.0) + production
                            )
                            machine.total_production += production
                    # Stretchers: credited in the stretcher block below when they actually produce
                    elif machine.machine_type != MachineType.STRETCHER:
                        machine.total_production += production

            # Wake idle stretchers now that buffer may have been updated (avoids millions of BUFFER_CHECK events)
            for machine_id, machine in self.machines.items():
                if machine.machine_type == MachineType.STRETCHER and machine.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
                    required = self._get_required_component_for_machine(machine_id)
                    if required and self.component_inventory.get(required, 0.0) > 0.0:
                        machine.state = MachineState.RUNNING
            
            # Process stretchers (consume from WIP buffer and produce finished products)
            for machine_id, machine in self.machines.items():
                if machine.machine_type == MachineType.STRETCHER and machine.state == MachineState.RUNNING:
                    _, mould_cavitation = self.machine_moulds.get(machine_id, (None, 1))
                    required_component = self._get_required_component_for_machine(machine_id)
                    if required_component:
                        available_stock = self.component_inventory.get(required_component, 0.0)
                        if available_stock > 0:
                            # Calculate production capacity
                            cycles_per_minute = 60.0 / machine.cycle_time_seconds if machine.cycle_time_seconds > 0 else 0.0
                            capacity = cycles_per_minute * mould_cavitation * elapsed_minutes
                            can_produce = min(available_stock, capacity)
                            
                            # Consume from buffer
                            self.component_inventory[required_component] = max(
                                0.0, available_stock - can_produce
                            )
                            
                            # Find final component
                            mould_id, _ = self.machine_moulds.get(machine_id, (None, 1))
                            if mould_id:
                                for component_id, process in self.component_processes.items():
                                    if (process.process_type == ProcessType.INJECTION_STRETCH and 
                                        process.stretch_mould_id == mould_id):
                                        component = self._component_by_id.get(component_id)
                                        if component:
                                            self.component_inventory[component.name] = (
                                                self.component_inventory.get(component.name, 0.0) + can_produce
                                            )
                                            self.finished_product_count += can_produce
                                            machine.total_production += can_produce
                                            break
        
        self.current_time = event.timestamp
        
        # Process event-specific logic
        if event.event_type == EventType.POWER_CUT_START:
            # Check if this is a periodic check or actual power cut
            if event.data.get('is_check', False):
                # Periodic check - test if power should fail
                if self.power_generator.should_power_fail():
                    # Actual power cut
                    self.power_on = False
                    duration = self.power_generator.get_outage_duration()
                    self.power_outage_end_time = self.current_time + duration
                    self.event_queue.push(SimulationEvent(
                        timestamp=self.power_outage_end_time,
                        event_type=EventType.POWER_RESTORED
                    ))
                    # All machines go DOWN
                    for machine_id, machine in self.machines.items():
                        machine.state = MachineState.DOWN
                # Schedule next power check
                self.event_queue.push(SimulationEvent(
                    timestamp=self.current_time + 10.0,
                    event_type=EventType.POWER_CUT_START,
                    data={'is_check': True}
                ))
            else:
                # Direct power cut event (not from periodic check)
                self.power_on = False
                duration = self.power_generator.get_outage_duration()
                self.power_outage_end_time = self.current_time + duration
                self.event_queue.push(SimulationEvent(
                    timestamp=self.power_outage_end_time,
                    event_type=EventType.POWER_RESTORED
                ))
                # All machines go DOWN
                for machine_id, machine in self.machines.items():
                    machine.state = MachineState.DOWN
        
        elif event.event_type == EventType.POWER_RESTORED:
            self.power_on = True
            self.power_outage_end_time = None
            # Machines will start rebooting on next state update
            # Schedule reboot complete events for machines that need it
            for machine_id, machine in self.machines.items():
                if machine.state == MachineState.DOWN and machine.electronic_wait_minutes > 0:
                    reboot_time = self.current_time + machine.electronic_wait_minutes
                    self.event_queue.push(SimulationEvent(
                        timestamp=reboot_time,
                        event_type=EventType.REBOOT_COMPLETE,
                        machine_id=machine_id
                    ))
        
        elif event.event_type == EventType.REBOOT_COMPLETE:
            # Reboot and heating run concurrently in _update_machine_state; only transition to RUNNING when both are done (or if no heating needed)
            machine = self.machines.get(event.machine_id)
            if machine and machine.state == MachineState.REBOOTING and not machine._needs_thermal_recovery():
                machine.state = MachineState.RUNNING
                machine.electronic_reboot_timer_minutes = 0.0
        
        elif event.event_type == EventType.PREHEAT_COMPLETE:
            machine = self.machines.get(event.machine_id)
            if machine:
                machine.state = MachineState.RUNNING
        
        elif event.event_type == EventType.BUFFER_CHECK:
            # Single check only (no reschedule - stretchers are woken when buffer is updated in the production block)
            machine = self.machines.get(event.machine_id)
            if machine and machine.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
                required_component = self._get_required_component_for_machine(event.machine_id)
                if required_component and self.component_inventory.get(required_component, 0.0) > 0.0:
                    machine.state = MachineState.RUNNING
        
        elif event.event_type == EventType.CHANGEOVER_START:
            machine_id = event.machine_id
            machine = self.machines.get(machine_id)
            if machine:
                # Machine enters changeover state (non-productive)
                machine.state = MachineState.DOWN  # Machine is down during changeover
                self.machines_in_changeover.add(machine_id)
                
                # Get moulds from event data
                from_mould_id = event.data.get('from_mould_id')
                to_mould_id = event.data.get('to_mould_id')
                
                if from_mould_id and to_mould_id:
                    from_mould = self._mould_by_id.get(from_mould_id)
                    to_mould = self._mould_by_id.get(to_mould_id)
                    
                    if from_mould and to_mould:
                        # Calculate changeover duration (current_time is already in minutes)
                        duration_minutes = changeover_duration(from_mould, to_mould, self.current_time)
                        
                        # Schedule changeover end event
                        changeover_end_time = self.current_time + duration_minutes
                        self.event_queue.push(SimulationEvent(
                            timestamp=changeover_end_time,
                            event_type=EventType.CHANGEOVER_END,
                            machine_id=machine_id,
                            data={'to_mould_id': to_mould_id}
                        ))
        
        elif event.event_type == EventType.CHANGEOVER_END:
            machine_id = event.machine_id
            machine = self.machines.get(machine_id)
            if machine:
                # Changeover complete - install new mould
                to_mould_id = event.data.get('to_mould_id')
                if to_mould_id:
                    to_mould = self._mould_by_id.get(to_mould_id)
                    if to_mould:
                        # Update mould assignment
                        self.current_mould_assignments[machine_id] = to_mould_id
                        self.machine_moulds[machine_id] = (to_mould_id, to_mould.cavitation)
                        machine.set_mould(to_mould_id)
                        
                        # NOTE: We do NOT persist MouldAssignment changes during simulation
                        # MouldAssignment is ground truth (what's actually mounted in factory)
                        # Simulation changes are ephemeral - only for this run
                        # The assignment will revert to ground truth on next simulation start
                        # To permanently change assignments, use the UI or import
                
                # Machine exits changeover state
                self.machines_in_changeover.discard(machine_id)
                
                # Machine can resume production (if power is on)
                if self.power_on:
                    # Check if machine needs reboot/preheat
                    if machine._needs_electronic_reboot():
                        machine.state = MachineState.REBOOTING
                        reboot_time = self.current_time + machine.electronic_wait_minutes
                        self.event_queue.push(SimulationEvent(
                            timestamp=reboot_time,
                            event_type=EventType.REBOOT_COMPLETE,
                            machine_id=machine_id
                        ))
                    elif machine._needs_thermal_recovery():
                        machine.state = MachineState.HEATING
                    else:
                        machine.state = MachineState.RUNNING
        
        # Power checks are now handled in POWER_CUT_START event processing
    
    def run(self):
        """
        Run the event-driven simulation.
        
        Returns:
            dict: Simulation results
        """
        # Reset all machines
        for machine in self.machines.values():
            machine.reset()
        
        # Reset state
        self.current_time = 0.0
        self.power_on = True
        self.next_power_check_time = 0.0
        self.power_outage_end_time = None
        self.component_inventory = {}
        self.finished_product_count = 0.0
        self.machines_in_changeover = set()
        
        # Reset current mould assignments
        self.current_mould_assignments = {}
        for machine_id, (mould_id, _) in self.machine_moulds.items():
            self.current_mould_assignments[machine_id] = mould_id
        
        for component in self._component_by_id.values():
            if component.is_intermediate:
                self.component_inventory[component.name] = component.initial_stock
        
        # Initialize event queue with periodic power checks only (every 10 min).
        # Stretchers are woken when buffer is updated in _process_event, so no BUFFER_CHECK events.
        self.event_queue.push(SimulationEvent(
            timestamp=10.0,
            event_type=EventType.POWER_CUT_START,
            data={'is_check': True}  # Mark as periodic check, not actual failure yet
        ))
        
        # Main event loop
        while self.current_time < self.simulation_duration_minutes:
            event = self.event_queue.pop()
            if event is None:
                # No more events, advance time to end
                remaining = self.simulation_duration_minutes - self.current_time
                if remaining > 0:
                    for machine_id in self.machines.keys():
                        self._update_machine_state(machine_id, remaining)
                    self._apply_production_credit_only_for_demand(remaining)
                self.current_time = self.simulation_duration_minutes
                break
            
            if event.timestamp > self.simulation_duration_minutes:
                # Event is beyond simulation end, process remaining time
                remaining = self.simulation_duration_minutes - self.current_time
                if remaining > 0:
                    for machine_id in self.machines.keys():
                        self._update_machine_state(machine_id, remaining)
                    self._apply_production_credit_only_for_demand(remaining)
                break
            
            self._process_event(event)
        
        # Calculate statistics
        total_electronic_wait = sum(m.total_electronic_wait_minutes for m in self.machines.values())
        total_thermal_wait = sum(m.total_thermal_wait_minutes for m in self.machines.values())
        total_material_starvation = sum(m.total_material_starvation_minutes for m in self.machines.values())
        total_downtime = sum(m.total_downtime_minutes for m in self.machines.values())
        
        total_demand = sum(self.component_demands.values())
        total_production = 0.0
        
        # Count production only for finished (non-intermediate) demanded components,
        # Only non-intermediate demanded components count. Intermediates are WIP; demand comparison is vs finished output.
        for component_id in self.component_demands.keys():
            component = self._component_by_id.get(component_id)
            if component and not component.is_intermediate:
                inventory = self.component_inventory.get(component.name, 0.0)
                total_production += inventory
        
        demand_met = total_production >= total_demand
        
        return {
            'total_production': total_production,
            'total_demand': total_demand,
            'demand_met': demand_met,
            'total_downtime_minutes': total_downtime,
            'total_electronic_wait_minutes': total_electronic_wait,
            'total_thermal_wait_minutes': total_thermal_wait,
            'total_material_starvation_minutes': total_material_starvation,
            'final_wip_buffers': self.component_inventory.copy(),
            'machine_statistics': {
                machine_id: machine.get_statistics() 
                for machine_id, machine in self.machines.items()
            }
        }

