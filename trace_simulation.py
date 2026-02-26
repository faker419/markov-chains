"""
Trace why simulation yields 0 production for a given config.

Usage:
  ./venv/bin/python trace_simulation.py [--config-id ID] [--database-url URL]

Prints: demanded components and their process flows, mould inventory,
machine-mould compatibility, and resulting assignments + produced/required component per machine.
"""
import argparse
import sys

from database import create_database_engine, get_session
from models import (
    SimulationConfig, ComponentDemand, ComponentProcess, Component,
    Mould, Machine, MachineMould, MouldInventory, MouldAssignment,
    MachineType, ProcessType,
)


def main():
    parser = argparse.ArgumentParser(description="Trace simulation setup for a config")
    parser.add_argument("--config-id", type=int, default=None, help="Config ID (default: latest)")
    parser.add_argument("--database-url", type=str, default="postgresql://localhost/markov_chains")
    args = parser.parse_args()

    try:
        engine = create_database_engine(args.database_url)
    except Exception as e:
        print(f"Error connecting: {e}", file=sys.stderr)
        sys.exit(1)

    session = get_session(engine)

    if args.config_id:
        config = session.query(SimulationConfig).filter_by(id=args.config_id).first()
    else:
        config = session.query(SimulationConfig).order_by(SimulationConfig.created_at.desc()).first()

    if not config:
        print("No config found.")
        session.close()
        sys.exit(0)

    print("=" * 70)
    print(f"CONFIG id={config.id}  name={config.name}")
    print("=" * 70)

    demands = session.query(ComponentDemand).filter_by(config_id=config.id).all()
    if not demands:
        print("No ComponentDemand rows for this config.")
        session.close()
        sys.exit(0)

    print("\n--- DEMANDED COMPONENTS & PROCESS FLOWS ---")
    injection_mould_ids = set()
    stretch_mould_ids = set()
    for cd in demands:
        comp = session.query(Component).filter_by(id=cd.component_id).first()
        proc = session.query(ComponentProcess).filter_by(component_id=cd.component_id).first()
        if not comp:
            print(f"  component_id={cd.component_id}  demand={cd.demand}  [Component not found]")
            continue
        if not proc:
            print(f"  {comp.name}  demand={cd.demand}  [NO ComponentProcess]")
            continue
        inj_m = session.query(Mould).filter_by(id=proc.injection_mould_id).first() if proc.injection_mould_id else None
        str_m = session.query(Mould).filter_by(id=proc.stretch_mould_id).first() if proc.stretch_mould_id else None
        if proc.injection_mould_id:
            injection_mould_ids.add(proc.injection_mould_id)
        if proc.stretch_mould_id:
            stretch_mould_ids.add(proc.stretch_mould_id)
        print(f"  {comp.name}  demand={cd.demand}  process_type={proc.process_type.value}")
        print(f"    injection_mould_id={proc.injection_mould_id}  ({inj_m.name if inj_m else 'None'})")
        print(f"    stretch_mould_id={proc.stretch_mould_id}  ({str_m.name if str_m else 'None'})")
        if proc.process_type == ProcessType.INJECTION_STRETCH and (not proc.injection_mould_id or not proc.stretch_mould_id):
            print("    >>> MISSING MOULDS for INJECTION_STRETCH - sim will not assign!")

    print("\n--- MOULD INVENTORY ---")
    invs = session.query(MouldInventory).all()
    if not invs:
        print("  (empty - process-flow assignment will use default 1 available)")
    for inv in invs:
        m = session.query(Mould).filter_by(id=inv.mould_id).first()
        print(f"  mould_id={inv.mould_id}  {m.name if m else '?'}  available={inv.quantity_available}  damaged={inv.quantity_damaged}")

    print("\n--- MACHINE-MOULD COMPATIBILITY (for injection/stretch moulds in demand) ---")
    for mould_id in injection_mould_ids | stretch_mould_ids:
        m = session.query(Mould).filter_by(id=mould_id).first()
        mms = session.query(MachineMould).filter_by(mould_id=mould_id).all()
        machines = [session.query(Machine).filter_by(id=mm.machine_id).first() for mm in mms]
        names = [ma.name for ma in machines if ma]
        types = [ma.machine_type.value if ma else "?" for ma in machines if ma]
        print(f"  mould_id={mould_id}  {m.name if m else '?'}  -> machines: {list(zip(names, types))}")

    print("\n--- MOULD ASSIGNMENT (active) ---")
    assignments = session.query(MouldAssignment).filter_by(is_active=True).all()
    for a in assignments:
        machine = session.query(Machine).filter_by(id=a.machine_id).first()
        mould = session.query(Mould).filter_by(id=a.mould_id).first()
        print(f"  {machine.name if machine else '?'} ({machine.machine_type.value if machine else '?'}) -> {mould.name if mould else '?'} (id={a.mould_id})")

    # Simulate _assign_moulds_from_process_flows
    print("\n--- PROCESS-FLOW ASSIGNMENT (simulated) ---")
    mould_availability = {}
    for inv in session.query(MouldInventory).all():
        mould_availability[inv.mould_id] = (inv.quantity_available, inv.quantity_damaged)
    active_assignments = {}
    for cd in demands:
        proc = session.query(ComponentProcess).filter_by(component_id=cd.component_id).first()
        if not proc:
            continue
        if proc.process_type == ProcessType.INJECTION_STRETCH:
            if proc.injection_mould_id:
                _assign(session, proc.injection_mould_id, MachineType.INJECTOR, mould_availability, active_assignments)
            if proc.stretch_mould_id:
                _assign(session, proc.stretch_mould_id, MachineType.STRETCHER, mould_availability, active_assignments)

    for machine_id, mould_id in active_assignments.items():
        machine = session.query(Machine).filter_by(id=machine_id).first()
        mould = session.query(Mould).filter_by(id=mould_id).first()
        print(f"  assigned: {machine.name if machine else '?'} ({machine.machine_type.value if machine else '?'}) -> {mould.name if mould else '?'}")

    if not active_assignments:
        print("  >>> NO ASSIGNMENTS - injectors/stretchers will not have moulds from process flows!")
        print("  Check: (1) ComponentProcess has injection_mould_id and stretch_mould_id set for INJECTION_STRETCH")
        print("         (2) MachineMould links those moulds to INJECTOR/STRETCHER machines")
        print("         (3) MouldInventory: if empty we use 1; if quantity_available=0 we skip")

    session.close()
    print("=" * 70)


def _assign(session, mould_id, machine_type, mould_availability, active_assignments):
    """Mirror of EventDrivenSimulation._assign_mould_to_machine."""
    from models import MachineMould
    mould = session.query(Mould).filter_by(id=mould_id).first()
    if not mould:
        return
    available, _ = mould_availability.get(mould_id, (1, 0))
    if available <= 0:
        return
    compatible = [mm.machine_id for mm in session.query(MachineMould).filter_by(mould_id=mould_id).all()]
    for machine in session.query(Machine).all():
        if (machine.machine_type == machine_type and
                machine.id not in active_assignments and
                machine.id in compatible):
            active_assignments[machine.id] = mould_id
            return


if __name__ == "__main__":
    main()
