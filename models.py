"""
Database models for the Stochastic Capacity Simulator.

Key design decisions:
- No tonnage system: machine-mould compatibility is defined explicitly via MachineMould
  (derived from the Mermaid factory graph, which already encodes all valid pairings)
- Per-machine thermal model using real °C values:
    preheat_target_temp  — temperature machine must reach before it can run (°C)
    heat_rate            — °C gained per minute when recovering
    decay_rate           — °C lost per minute when idle / powered down
  Machines with preheat_target_temp = 0 never enter HEATING state (all EBM, SBM,
  and non-preform IM machines)
- Event-driven simulation: no fixed time step assumed in the model layer.
  simulation_days and monte_carlo_runs are runtime inputs on SimulationConfig.
"""
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Enum
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from datetime import datetime
import enum

Base = declarative_base()


# ─────────────────────────────────────────────────────────────────────────────
# ENUMERATIONS
# ─────────────────────────────────────────────────────────────────────────────

class MachineType(enum.Enum):
    """
    Broad machine category — used by the scheduler to route work correctly.
    INJECTOR  : IM machines (produce preforms or direct-injection components)
    STRETCHER : SBM machines (consume preforms, produce PET bottles)
    BLOW      : BM machines  (extrusion blow moulding — no preform dependency)
    """
    INJECTOR  = "injector"
    STRETCHER = "stretcher"
    BLOW      = "blow"


class MachineState(enum.Enum):
    """
    Live state of a machine at any simulation clock tick.
    Transitions:
      RUNNING → DOWN                        (power cut / maintenance event)
      DOWN    → REBOOTING                   (power restored; injectors only)
      DOWN    → RUNNING                     (power restored; BM / SBM — no reboot needed)
      REBOOTING → HEATING                   (reboot complete; preheat_target_temp > 0)
      REBOOTING → RUNNING                   (reboot complete; preheat_target_temp == 0)
      HEATING   → RUNNING                   (current_temp >= preheat_target_temp)
      RUNNING   → IDLE_WAITING_FOR_MATERIAL (WIP buffer empty; STRETCHER machines only)
      IDLE_WAITING_FOR_MATERIAL → RUNNING   (preforms arrive in buffer)
    """
    RUNNING                    = "running"
    DOWN                       = "down"
    REBOOTING                  = "rebooting"
    HEATING                    = "heating"
    IDLE_WAITING_FOR_MATERIAL  = "idle_waiting_for_material"


class ProcessType(enum.Enum):
    """
    Production route for a finished component.
    DIRECT_BLOW       : BM machine → finished component directly
    DIRECT_INJECTION  : IM machine → finished component directly (caps, covers, jars)
    INJECTION_STRETCH : IM machine → preform (WIP buffer) → SBM machine → finished bottle
    """
    DIRECT_BLOW       = "direct_blow"
    DIRECT_INJECTION  = "direct_injection"
    INJECTION_STRETCH = "injection_stretch"


class RunnerType(enum.Enum):
    """
    Mould runner system type.
    HOT_RUNNER  : Heated runner system - no material waste, faster cycles
    COLD_RUNNER : Traditional runner system - material waste, gate removal time
    """
    HOT_RUNNER  = "hot_runner"
    COLD_RUNNER = "cold_runner"


# ─────────────────────────────────────────────────────────────────────────────
# MACHINE
# ─────────────────────────────────────────────────────────────────────────────

class Machine(Base):
    """
    Physical machine on the factory floor.

    Thermal model (per-machine, °C):
      preheat_target_temp  Target operating temperature (°C). Set to 0 for machines
                           that need no warm-up (all BM, all SBM, most IM).
                           IM1 and IM10 (hot-runner preform injectors) use ~220°C.
      heat_rate            °C gained per minute while the machine is heating.
                           Example: 220°C target / 240 min (4 hr cold start) ≈ 0.92 °C/min
      decay_rate           °C lost per minute while the machine is powered off / idle.
                           Example: 0.1 °C/min means a 10-min outage loses only 1°C
                           (negligible); a 4-hr outage loses 24°C out of 220°C.
      current_temp         NOT persisted — initialised and tracked by the simulation
                           engine at runtime. Starts at preheat_target_temp (machine
                           assumed warm at simulation start) or 0 for a cold-start run.

    Power-restoration delay:
      electronic_wait_minutes  Minutes the machine spends in REBOOTING after power
                               returns. Default 40 min for injectors; 0 for BM/SBM.
    """
    __tablename__ = 'machines'
    
    id                      = Column(Integer, primary_key=True)
    name                    = Column(String(100), nullable=False, unique=True)
    machine_type            = Column(Enum(MachineType), nullable=False)

    # Production rate (required for all machines)
    cycle_time_seconds      = Column(Float, nullable=False)   # seconds per mould cycle
    
    # Power-restoration electronics delay
    electronic_wait_minutes = Column(Float, default=0.0)      # 0 for BM/SBM; ~40 for injectors

    # Thermal model — all in °C
    requires_heating        = Column(Boolean, default=False)  # Whether machine requires preheating
    preheat_target_temp     = Column(Float, default=0.0)      # Target operating temperature (°C) when requires_heating=True
    heat_rate               = Column(Float, default=0.0)      # °C / minute gained while heating
    decay_rate              = Column(Float, default=0.0)      # °C / minute lost while powered off
    
    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    machine_moulds      = relationship("MachineMould",    back_populates="machine")
    downtime_events     = relationship("DowntimeEvent",   back_populates="machine")
    mould_assignments   = relationship("MouldAssignment", back_populates="machine")


# ─────────────────────────────────────────────────────────────────────────────
# MOULD
# ─────────────────────────────────────────────────────────────────────────────

class Mould(Base):
    """
    Physical mould tool mounted on a machine.

    Compatible machines are listed explicitly in MachineMould — no tonnage check.
    Which machines can run this mould is determined by what the Mermaid graph shows,
    not by a tonnage lookup.

    cavitation      Number of parts produced per cycle (e.g. 24-cavity cap mould
                    produces 24 caps per cycle_time_seconds).
    runner_type     Hot runner or cold runner system. Affects cycle time efficiency
                    (cold runner has waste and gate removal time).
    is_hot_runner   Boolean flag for simulation logic. True = hot runner mould (requires
                    preheat, affects changeover duration). False = cold runner or EBM/SBM
                    (no thermal sensitivity, can resume immediately after outage).
    mould_group     Group name for mould sets (e.g. "Spout Red Cover" for DI1, DI28, DI30).
                    Moulds with the same group are copies of the same design but distinct
                    physical instances with different wear/cycle times.
    copy_number     Copy number within the set (e.g. 1, 2, 3 for "mould 1/3", "2/3", "3/3").
                    NULL for single-copy moulds or if not specified.
    """
    __tablename__ = 'moulds'
    
    id              = Column(Integer, primary_key=True)
    name            = Column(String(100), nullable=False, unique=True)
    cavitation      = Column(Integer, default=1)
    runner_type     = Column(Enum(RunnerType), nullable=True)  # None = unknown/not specified
    is_hot_runner   = Column(Boolean, default=False)  # For simulation: changeover duration logic
    mould_group     = Column(String(100), nullable=True)  # Group name for mould sets
    copy_number     = Column(Integer, nullable=True)  # Copy number (1, 2, 3, etc.)

    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    machine_moulds      = relationship("MachineMould",   back_populates="mould")
    component_moulds    = relationship("ComponentMould", back_populates="mould")
    inventory           = relationship("MouldInventory", back_populates="mould", uselist=False)
    assignments         = relationship("MouldAssignment", back_populates="mould")


# ─────────────────────────────────────────────────────────────────────────────
# MACHINE ↔ MOULD COMPATIBILITY
# ─────────────────────────────────────────────────────────────────────────────

class MachineMould(Base):
    """
    Explicit machine-mould compatibility table.

    A row here means: this mould CAN be mounted on this machine.
    Populate directly from the Mermaid factory graph — no tonnage inference needed.

    Example entries derived from the graph:
      (BM1, EBM1_125ml_Rambo)
      (BM2, EBM1_125ml_Rambo)
      (BM3, EBM1_125ml_Rambo)
      (BM3, EBM3_ZGERMPPROPP)
      (IM4, DI1_Spout_Red_Cover)
      (IM5, DI28_Spout_Red_Cover_2)
      (IM10, M13_13p5g_Preform)
      (IM10, M20_20g_Preform)
      ...
    """
    __tablename__ = 'machine_moulds'
    
    id          = Column(Integer, primary_key=True)
    machine_id  = Column(Integer, ForeignKey('machines.id'), nullable=False)
    mould_id    = Column(Integer, ForeignKey('moulds.id'),   nullable=False)
    created_at  = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    machine = relationship("Machine", back_populates="machine_moulds")
    mould   = relationship("Mould",   back_populates="machine_moulds")


# ─────────────────────────────────────────────────────────────────────────────
# COMPONENT (finished product or intermediate)
# ─────────────────────────────────────────────────────────────────────────────

class Component(Base):
    """
    Anything the factory produces — either a finished sellable product or an
    intermediate WIP component (preforms).

    is_intermediate = True  → preform; accumulates in a WIP buffer; consumed
                              by STRETCHER machines. initial_stock sets the
                              buffer level at simulation start.
    is_intermediate = False → finished component; counted toward demand fulfilment.
    demand          = total units to produce over the simulation period
                      (simulation_days on SimulationConfig controls the time window).
    """
    __tablename__ = 'components'

    id              = Column(Integer, primary_key=True)
    name            = Column(String(100), nullable=False, unique=True)
    demand          = Column(Float, default=0.0)
    is_intermediate = Column(Boolean, default=False)
    initial_stock   = Column(Float, default=0.0)   # WIP buffer at simulation day 0

    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    process_flow        = relationship("ComponentProcess", back_populates="component", uselist=False)
    component_moulds    = relationship("ComponentMould",   back_populates="component")


# ─────────────────────────────────────────────────────────────────────────────
# COMPONENT ↔ MOULD LINK
# ─────────────────────────────────────────────────────────────────────────────

class ComponentMould(Base):
    """Links a component to the mould(s) that produce it (for direct processes)."""
    __tablename__ = 'component_moulds'
    
    id              = Column(Integer, primary_key=True)
    component_id    = Column(Integer, ForeignKey('components.id'), nullable=False)
    mould_id        = Column(Integer, ForeignKey('moulds.id'),     nullable=False)
    created_at      = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    component   = relationship("Component", back_populates="component_moulds")
    mould       = relationship("Mould",     back_populates="component_moulds")


# ─────────────────────────────────────────────────────────────────────────────
# COMPONENT PROCESS FLOW
# ─────────────────────────────────────────────────────────────────────────────

class ComponentProcess(Base):
    """
    Defines the production route for one finished component.
    Exactly one row per component.

    DIRECT_BLOW:
      blow_mould_id   → the EBM mould; any machine in MachineMould for that mould can run it

    DIRECT_INJECTION:
      injection_mould_id → the IM mould; any compatible machine can run it

    INJECTION_STRETCH:
      injection_mould_id → preform mould (IM1 or IM10)
      stretch_mould_id   → stretch blow mould (SBM fleet)
      allowed_preform_ids → JSON list of Component IDs that are valid preform inputs
                            e.g. "[3, 4]" meaning 20g or 25g preforms both accepted
    """
    __tablename__ = 'component_processes'
    
    id                  = Column(Integer, primary_key=True)
    component_id        = Column(Integer, ForeignKey('components.id'), nullable=False, unique=True)
    process_type        = Column(Enum(ProcessType), nullable=False)

    injection_mould_id  = Column(Integer, ForeignKey('moulds.id'), nullable=True)
    stretch_mould_id    = Column(Integer, ForeignKey('moulds.id'), nullable=True)
    blow_mould_id       = Column(Integer, ForeignKey('moulds.id'), nullable=True)

    # JSON array of Component IDs for valid preform inputs (INJECTION_STRETCH only)
    # e.g. "[3, 4]" — the stretch machine will accept 20g or 25g preforms
    allowed_preform_ids = Column(String(500), nullable=True)
    
    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    component       = relationship("Component", back_populates="process_flow")
    injection_mould = relationship("Mould", foreign_keys=[injection_mould_id])
    stretch_mould   = relationship("Mould", foreign_keys=[stretch_mould_id])
    blow_mould      = relationship("Mould", foreign_keys=[blow_mould_id])


# ─────────────────────────────────────────────────────────────────────────────
# MOULD INVENTORY & ASSIGNMENT
# ─────────────────────────────────────────────────────────────────────────────

class MouldInventory(Base):
    """How many physical copies of each mould type exist in the factory."""
    __tablename__ = 'mould_inventory'
    
    id                  = Column(Integer, primary_key=True)
    mould_id            = Column(Integer, ForeignKey('moulds.id'), nullable=False)
    quantity_available  = Column(Integer, default=1)
    quantity_damaged    = Column(Integer, default=0)

    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    mould = relationship("Mould", back_populates="inventory")


class MouldAssignment(Base):
    """
    Tracks which mould is currently mounted on which machine.
    The simulation engine reads this to know the starting mould state and writes
    to it when a changeover event fires.
    """
    __tablename__ = 'mould_assignments'
    
    id              = Column(Integer, primary_key=True)
    machine_id      = Column(Integer, ForeignKey('machines.id'), nullable=False)
    mould_id        = Column(Integer, ForeignKey('moulds.id'),   nullable=False)
    is_active       = Column(Boolean, default=True)
    assigned_at     = Column(DateTime, default=datetime.utcnow)
    unassigned_at   = Column(DateTime, nullable=True)
    
    # Relationships
    machine = relationship("Machine", back_populates="mould_assignments")
    mould   = relationship("Mould",   back_populates="assignments")


# ─────────────────────────────────────────────────────────────────────────────
# DOWNTIME EVENTS
# ─────────────────────────────────────────────────────────────────────────────

class DowntimeEvent(Base):
    """
    Historical downtime record — used to calibrate power-cut probability and
    maintenance frequency distributions for the Markov Chain generator.

    reason examples: "power_outage", "maintenance", "thermal_recovery", "material_starvation"
    """
    __tablename__ = 'downtime_events'
    
    id                  = Column(Integer, primary_key=True)
    machine_id          = Column(Integer, ForeignKey('machines.id'), nullable=False)
    start_time          = Column(DateTime, nullable=False)
    end_time            = Column(DateTime, nullable=True)
    duration_minutes    = Column(Float, nullable=False)
    reason              = Column(String(100), nullable=True)
    created_at          = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    machine = relationship("Machine", back_populates="downtime_events")


# ─────────────────────────────────────────────────────────────────────────────
# SIMULATION CONFIG & RESULTS
# ─────────────────────────────────────────────────────────────────────────────

class SimulationConfig(Base):
    """
    Parameters for one simulation run set.

    simulation_days    : forward horizon (e.g. 90, 180, 360) — runtime input
    monte_carlo_runs   : number of independent Monte Carlo cycles — runtime input
    """
    __tablename__ = 'simulation_config'
    
    id                  = Column(Integer, primary_key=True)
    name                = Column(String(100), nullable=False)
    simulation_days     = Column(Integer, default=360)
    monte_carlo_runs   = Column(Integer, default=500)

    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ComponentDemand(Base):
    """Per-component demand targets linked to a SimulationConfig."""
    __tablename__ = 'component_demands'

    id              = Column(Integer, primary_key=True)
    config_id       = Column(Integer, ForeignKey('simulation_config.id'), nullable=False)
    component_id    = Column(Integer, ForeignKey('components.id'),        nullable=False)
    demand          = Column(Float, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    config      = relationship("SimulationConfig", foreign_keys=[config_id])
    component   = relationship("Component",        foreign_keys=[component_id])


class SimulationResult(Base):
    """
    Output of one Monte Carlo run (one of monte_carlo_runs independent cycles).
    Aggregate across runs in the application layer to get P10/P50/P90.
    """
    __tablename__ = 'simulation_results'
    
    id                          = Column(Integer, primary_key=True)
    config_id                   = Column(Integer, ForeignKey('simulation_config.id'), nullable=False)
    run_number                  = Column(Integer, nullable=False)
    total_production            = Column(Float, nullable=False)
    total_downtime_minutes      = Column(Float, default=0.0)
    electronic_wait_minutes     = Column(Float, default=0.0)
    thermal_wait_minutes        = Column(Float, default=0.0)
    material_starvation_minutes = Column(Float, default=0.0)
    demand_met                  = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)


class GapAnalysis(Base):
    """
    Post-simulation bottleneck analysis and purchase recommendations.

    Bottleneck priority (set by analyzer):
      1. material_starvation  → recommend WIP_BUFFER increase
      2. electronic_wait      → recommend UPS (when electronic_wait_ratio > 50%)
      3. thermal_wait         → recommend additional machine or shift change
      4. physical capacity    → recommend machine or mould purchase
    """
    __tablename__ = 'gap_analysis'
    
    id                          = Column(Integer, primary_key=True)
    config_id                   = Column(Integer, ForeignKey('simulation_config.id'), nullable=False)
    p10_production              = Column(Float, nullable=False)
    demand                      = Column(Float, nullable=False)
    shortfall                   = Column(Float, nullable=False)
    avg_electronic_wait_minutes = Column(Float, default=0.0)
    avg_thermal_wait_minutes    = Column(Float, default=0.0)
    avg_downtime_minutes        = Column(Float, default=0.0)
    recommended_ups_count       = Column(Integer, default=0)
    recommended_machines_count  = Column(Integer, default=0)
    recommended_moulds_count    = Column(Integer, default=0)
    recommendation_details      = Column(String(1000), nullable=True)  # JSON
    
    created_at = Column(DateTime, default=datetime.utcnow)


# ─────────────────────────────────────────────────────────────────────────────
# DATABASE INITIALISATION HELPER
# ─────────────────────────────────────────────────────────────────────────────

def init_db(connection_string: str):
    """
    Create all tables in the database.
    Call once on first run: init_db("postgresql://user:pass@localhost/markov_chains")
    """
    engine = create_engine(connection_string)
    Base.metadata.create_all(engine)
    return engine


def get_session(engine):
    Session = sessionmaker(bind=engine)
    return Session()

