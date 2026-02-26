"""
Machine class with state machine and thermal tracking.

Uses per-machine thermal model with real °C values:
- preheat_target_temp: Target operating temperature (°C). 0 = no warm-up needed.
- heat_rate: °C gained per minute while heating.
- decay_rate: °C lost per minute when powered off.
- current_temp: Live temperature tracked at runtime (not persisted).
"""
import random
from enum import Enum
from models import MachineType, MachineState


class Machine:
    """
    Digital twin of a physical machine with state tracking.
    
    Tracks:
    - Current temperature in °C (not persisted, runtime only)
    - Machine state (RUNNING, DOWN, REBOOTING, HEATING, IDLE_WAITING_FOR_MATERIAL)
    - Electronic reboot timer
    - Thermal recovery state
    """
    
    # Simulation parameters
    MINUTES_PER_STEP = 10  # 10-minute simulation steps
    
    def __init__(self, machine_id, name, machine_type, cycle_time_seconds,
                 electronic_wait_minutes=40.0, requires_heating=False,
                 preheat_target_temp=0.0, heat_rate=0.0, decay_rate=0.0, warm_start=True):
        self.machine_id = machine_id
        self.name = name
        self.machine_type = machine_type
        self.cycle_time_seconds = cycle_time_seconds
        
        # Machine-specific penalty constants
        self.electronic_wait_minutes = electronic_wait_minutes  # Minutes in REBOOTING state
        
        # Thermal model — all in °C
        self.requires_heating = requires_heating  # Whether machine requires preheating
        self.preheat_target_temp = preheat_target_temp  # Target operating temperature (°C)
        self.heat_rate = heat_rate  # °C gained per minute while heating
        self.decay_rate = decay_rate  # °C lost per minute when powered off
        
        # State variables
        # Initialize temperature: warm_start = True means start at target temp, False = cold start (0°C)
        self.current_temp = preheat_target_temp if warm_start else 0.0
        self.state = MachineState.RUNNING
        self.electronic_reboot_timer_minutes = 0.0
        
        # Current mould configuration (set during simulation)
        self.current_mould_id = None
        
        # Statistics tracking
        self.total_electronic_wait_minutes = 0.0
        self.total_thermal_wait_minutes = 0.0
        self.total_material_starvation_minutes = 0.0  # WIP buffer starvation time
        self.total_running_minutes = 0.0
        self.total_downtime_minutes = 0.0
        self.total_production = 0.0
    
    def step(self, power_on, mould_cavitation=1, material_available=True):
        """
        Execute one 10-minute simulation step.
        
        Args:
            power_on: Boolean indicating if power is available
            mould_cavitation: Number of parallel cavities (default 1)
            material_available: Boolean indicating if WIP buffer has material (for consumers)
        
        Returns:
            production_count: Units produced in this step
        """
        production_count = 0.0
        
        if not power_on:
            # Power is off - machine goes down
            self._handle_power_loss()
        else:
            # Power is on - process state transitions
            # Check material availability for consumer machines (stretchers, etc.)
            if not material_available and self._is_consumer_machine():
                if self.state == MachineState.RUNNING:
                    self.state = MachineState.IDLE_WAITING_FOR_MATERIAL
                elif self.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
                    # Already waiting, count starvation time
                    self.total_material_starvation_minutes += self.MINUTES_PER_STEP
                    self.total_downtime_minutes += self.MINUTES_PER_STEP
                    return 0.0
            elif material_available and self.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
                # Material available again, resume production
                self.state = MachineState.RUNNING
            
            # Process state transitions if not starved
            if self.state != MachineState.IDLE_WAITING_FOR_MATERIAL:
                production_count = self._process_state_transitions(mould_cavitation)
        
        # Update statistics
        if self.state == MachineState.RUNNING:
            self.total_running_minutes += self.MINUTES_PER_STEP
        elif self.state == MachineState.IDLE_WAITING_FOR_MATERIAL:
            self.total_material_starvation_minutes += self.MINUTES_PER_STEP
            self.total_downtime_minutes += self.MINUTES_PER_STEP
        else:
            self.total_downtime_minutes += self.MINUTES_PER_STEP
        
        return production_count
    
    def _is_consumer_machine(self):
        """Check if this machine consumes WIP components (e.g., stretcher)."""
        return self.machine_type == MachineType.STRETCHER
    
    def _handle_power_loss(self):
        """Handle power loss event."""
        self.state = MachineState.DOWN
        
        # Thermal decay: temperature drops when power is off
        # Apply decay_rate (°C/min) for the duration of this step
        if self.requires_heating:  # Only machines that need preheating lose temperature
            temp_loss = self.decay_rate * self.MINUTES_PER_STEP
            self.current_temp = max(0.0, self.current_temp - temp_loss)
        
        # Electronic reboot timer resets (will be set when power returns)
        self.electronic_reboot_timer_minutes = 0.0
    
    def _process_state_transitions(self, mould_cavitation):
        """Process state machine transitions when power is on."""
        production_count = 0.0
        
        if self.state == MachineState.DOWN:
            # Power just returned - check what recovery is needed
            needs_reboot = self._needs_electronic_reboot()
            needs_heating = self._needs_thermal_recovery()
            
            if needs_reboot:
                # Set reboot time using machine-specific constant (with some variation)
                # If electronic_wait_minutes is 0, no reboot needed
                if self.electronic_wait_minutes > 0:
                    variation = random.uniform(0.8, 1.2)
                    self.electronic_reboot_timer_minutes = self.electronic_wait_minutes * variation
                else:
                    self.electronic_reboot_timer_minutes = 0.0
                
                # If both reboot and heating are needed, do them concurrently
                if needs_heating:
                    self.state = MachineState.REBOOTING  # Will heat up during reboot
                elif self.electronic_reboot_timer_minutes > 0:
                    self.state = MachineState.REBOOTING
                else:
                    self.state = MachineState.RUNNING
            elif needs_heating:
                self.state = MachineState.HEATING
            else:
                self.state = MachineState.RUNNING
        
        elif self.state == MachineState.REBOOTING:
            # Reboot and heating happen concurrently
            # Count down electronic reboot timer
            if self.electronic_reboot_timer_minutes > 0:
                self.electronic_reboot_timer_minutes -= self.MINUTES_PER_STEP
                self.total_electronic_wait_minutes += self.MINUTES_PER_STEP
            
            # Simultaneously heat up if needed (concurrent with reboot)
            reboot_complete = self.electronic_reboot_timer_minutes <= 0
            heating_complete = True
            
            if self._needs_thermal_recovery():
                # Actively heating up while rebooting
                if self.requires_heating and self.heat_rate > 0:
                    temp_increase = self.heat_rate * self.MINUTES_PER_STEP
                    self.current_temp = min(self.preheat_target_temp, self.current_temp + temp_increase)
                    self.total_thermal_wait_minutes += self.MINUTES_PER_STEP
                    heating_complete = self.current_temp >= self.preheat_target_temp
                else:
                    heating_complete = True
            
            # Only transition to RUNNING when BOTH reboot and heating are complete
            # The bottleneck is whichever takes longer
            if reboot_complete and heating_complete:
                self.state = MachineState.RUNNING
        
        elif self.state == MachineState.HEATING:
            # Thermal recovery: actively heating up (no reboot needed)
            if self.requires_heating and self.heat_rate > 0:
                # Heat up using heat_rate (°C/min)
                temp_increase = self.heat_rate * self.MINUTES_PER_STEP
                self.current_temp = min(self.preheat_target_temp, self.current_temp + temp_increase)
                self.total_thermal_wait_minutes += self.MINUTES_PER_STEP
                
                # Check if we've reached target temperature
                if self.current_temp >= self.preheat_target_temp:
                    self.state = MachineState.RUNNING
            else:
                # No preheat needed, should not be in HEATING state
                self.state = MachineState.RUNNING
        
        elif self.state == MachineState.RUNNING:
            # Machine is running - produce units
            # Production calculation: (600 seconds / cycle_time) × cavitation
            # Example: 18-second cycle, 20 cavities = (600/18) × 20 = 666.67 units per 10-minute step
            cycles_per_step = (600.0 / self.cycle_time_seconds)  # 600 seconds = 10 minutes
            production_count = cycles_per_step * mould_cavitation
        
        return production_count
    
    def _needs_electronic_reboot(self):
        """Check if machine needs electronic reboot after power loss."""
        # Machine needs reboot if electronic_wait_minutes > 0
        # If set to 0, no reboot needed (auto-starts when power returns)
        return self.electronic_wait_minutes > 0
    
    def _needs_thermal_recovery(self):
        """Check if machine needs thermal recovery."""
        # Thermal recovery needed if:
        # 1. Machine requires heating (requires_heating = True)
        # 2. Current temperature is below target
        if self.requires_heating:
            return self.current_temp < self.preheat_target_temp
        return False
    
    def set_mould(self, mould_id):
        """Set the current mould configuration for this machine."""
        self.current_mould_id = mould_id
        # Note: Thermal behavior is now per-machine, not per-mould
    
    def reset(self, warm_start=True):
        """Reset machine to initial state for a new simulation run.
        
        Args:
            warm_start: If True, start at preheat_target_temp. If False, cold start at 0°C.
        """
        self.current_temp = self.preheat_target_temp if warm_start else 0.0
        self.state = MachineState.RUNNING
        self.electronic_reboot_timer_minutes = 0.0
        self.total_electronic_wait_minutes = 0.0
        self.total_thermal_wait_minutes = 0.0
        self.total_material_starvation_minutes = 0.0
        self.total_running_minutes = 0.0
        self.total_downtime_minutes = 0.0
        self.total_production = 0.0
        # Note: current_mould_id is set during simulation setup
    
    def get_statistics(self):
        """Get statistics for this machine."""
        total_active_time = self.total_running_minutes + self.total_downtime_minutes
        return {
            'machine_id': self.machine_id,
            'name': self.name,
            'machine_type': self.machine_type.value,
            'total_production': self.total_production,
            'total_running_minutes': self.total_running_minutes,
            'total_downtime_minutes': self.total_downtime_minutes,
            'total_electronic_wait_minutes': self.total_electronic_wait_minutes,
            'total_thermal_wait_minutes': self.total_thermal_wait_minutes,
            'total_material_starvation_minutes': self.total_material_starvation_minutes,
            'efficiency_pct': (self.total_running_minutes / total_active_time * 100) 
                              if total_active_time > 0 else 0.0
        }

