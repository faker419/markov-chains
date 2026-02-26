"""
Create missing ComponentProcess (INJECTION_STRETCH) rows for stretch bottle components.

Use this when your DB was seeded before process flows were added to the seed, so demanded
stretch components have no ComponentProcess and the simulation yields 0 production.

Usage:
  ./venv/bin/python create_missing_process_flows.py [--database-url URL]

Idempotent: skips components that already have a process.
"""
import argparse
import json
import re
import sys

from database import create_database_engine, get_session
from models import Component, ComponentMould, ComponentProcess, ProcessType


def main():
    parser = argparse.ArgumentParser(description="Create missing INJECTION_STRETCH process flows")
    parser.add_argument("--database-url", type=str, default="postgresql://localhost/markov_chains")
    args = parser.parse_args()

    try:
        engine = create_database_engine(args.database_url)
    except Exception as e:
        print(f"Error connecting: {e}", file=sys.stderr)
        sys.exit(1)

    session = get_session(engine)

    injection_mould_by_preform = {}
    for comp in session.query(Component).filter_by(is_intermediate=True).all():
        cm = session.query(ComponentMould).filter_by(component_id=comp.id).first()
        if cm:
            injection_mould_by_preform[comp.id] = cm.mould_id

    created = 0
    for comp in session.query(Component).filter_by(is_intermediate=False).all():
        if session.query(ComponentProcess).filter_by(component_id=comp.id).first():
            continue
        cm = session.query(ComponentMould).filter_by(component_id=comp.id).first()
        if not cm:
            continue
        stretch_mould_id = cm.mould_id
        match = re.search(r'\s+from\s+(\d+\.?\d*)g\s*', comp.name, re.IGNORECASE)
        if not match:
            continue
        weight = match.group(1)
        preform = session.query(Component).filter(
            Component.is_intermediate == True,
            Component.name.ilike(f'{weight}g%')
        ).first()
        if not preform or preform.id not in injection_mould_by_preform:
            continue
        injection_mould_id = injection_mould_by_preform[preform.id]
        session.add(ComponentProcess(
            component_id=comp.id,
            process_type=ProcessType.INJECTION_STRETCH,
            injection_mould_id=injection_mould_id,
            stretch_mould_id=stretch_mould_id,
            allowed_preform_ids=json.dumps([preform.id])
        ))
        created += 1
        print(f"  Created process for: {comp.name}")

    session.commit()
    session.close()
    print(f"\nCreated {created} ComponentProcess row(s). Re-run simulation to see production.")


if __name__ == "__main__":
    main()
