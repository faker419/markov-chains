"""
Export database to JSON format.
"""
from sqlalchemy.orm import Session
from sqlalchemy.orm import class_mapper
from models import (
    Machine, Mould, Component, MachineMould, ComponentMould, ComponentProcess,
    MachineType, ProcessType, RunnerType, MouldInventory, ComponentDemand
)
import json
from datetime import datetime


def export_to_json(session: Session) -> dict:
    """
    Export current database state to JSON format.
    
    Returns:
        Dictionary containing all database entities
    """
    def serialize_model(obj):
        """Serialize a SQLAlchemy model to dict."""
        if obj is None:
            return None
        
        mapper = class_mapper(obj.__class__)
        result = {}
        for column in mapper.columns:
            value = getattr(obj, column.name)
            if isinstance(value, datetime):
                result[column.name] = value.isoformat()
            elif hasattr(value, 'value'):  # Enum
                result[column.name] = value.value
            else:
                result[column.name] = value
        return result
    
    data = {
        'export_date': datetime.utcnow().isoformat(),
        'version': '1.0',
        'machines': [],
        'moulds': [],
        'components': [],
        'machine_moulds': [],
        'component_moulds': [],
        'component_processes': [],
        'mould_inventory': [],
        'component_demands': []
    }
    
    # Export machines
    machines = session.query(Machine).all()
    for machine in machines:
        data['machines'].append(serialize_model(machine))
    
    # Export moulds
    moulds = session.query(Mould).all()
    for mould in moulds:
        data['moulds'].append(serialize_model(mould))
    
    # Export components
    components = session.query(Component).all()
    for component in components:
        data['components'].append(serialize_model(component))
    
    # Export relationships
    machine_moulds = session.query(MachineMould).all()
    for mm in machine_moulds:
        data['machine_moulds'].append(serialize_model(mm))
    
    component_moulds = session.query(ComponentMould).all()
    for cm in component_moulds:
        data['component_moulds'].append(serialize_model(cm))
    
    component_processes = session.query(ComponentProcess).all()
    for cp in component_processes:
        data['component_processes'].append(serialize_model(cp))
    
    mould_inventory = session.query(MouldInventory).all()
    for inv in mould_inventory:
        data['mould_inventory'].append(serialize_model(inv))
    
    component_demands = session.query(ComponentDemand).all()
    for cd in component_demands:
        data['component_demands'].append(serialize_model(cd))
    
    return data


def export_to_json_string(session: Session, indent: int = 2) -> str:
    """Export to JSON string."""
    data = export_to_json(session)
    return json.dumps(data, indent=indent, ensure_ascii=False)

