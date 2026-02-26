"""
Seed database from Mermaid factory graph.

Parses production_flow.txt (Mermaid diagram) and creates:
- Machines (if they don't exist)
- Moulds (if they don't exist)
- MachineMould relationships (explicit compatibility from solid-line edges)
- Components (from mould -> product edges in the graph)
- ComponentMould relationships (links components to moulds that produce them)

Terminology: We use "Components" (not "Products"). Components can be:
- Intermediate (is_intermediate=True): Preforms stored in WIP buffers
- Final (is_intermediate=False): Finished products that count toward demand

Only processes solid-line edges (-->), not dashed lines (-.->).
"""
import re
import sys
from sqlalchemy.orm import Session
from models import (
    Machine, Mould, MachineMould, ComponentMould, Component, MouldAssignment,
    MachineType, RunnerType, Base, ComponentProcess, ProcessType
)
from datetime import datetime
from database import create_database_engine, get_session


# Machine name mappings from graph to database
MACHINE_NAME_MAP = {
    'IM1': 'IM1',
    'IM10': 'IM10',
    'IM2': 'IM2',
    'IM4': 'IM4',
    'IM5': 'IM5',
    'IM6': 'IM6',
    'IM7': 'IM7',
    'IM8': 'IM8',
    'IM9': 'IM9',
    'IM11': 'IM11',
    'IM12': 'IM12',
    'IM13': 'IM13',
    'BM1': 'BM1',
    'BM2': 'BM2',
    'BM3': 'BM3',
    'BM4': 'BM4',
    'BM5': 'BM5',
    'BM6': 'BM6',
    'BM7': 'BM7',
    'BM8': 'BM8',
    'BM9': 'BM9',
    'BM10': 'BM10',
    'BM11': 'BM11',
    'BM12': 'BM12',
    'BM13': 'BM13',
    'BM14': 'BM14',
    'SBM_FLEET': 'SBM_FLEET',  # Will be expanded to SBM2-SBM6
    'SBM1': 'SBM1',
    'SBM2': 'SBM2',
    'SBM3': 'SBM3',
    'SBM4': 'SBM4',
    'SBM5': 'SBM5',
    'SBM6': 'SBM6',
}


def parse_mermaid_graph(file_path: str):
    """
    Parse Mermaid graph file and extract machine-mould relationships.
    
    Now tracks both solid (-->) and dashed (-.->) lines separately.
    Solid lines = active assignments, dashed lines = compatible but inactive.
    
    Returns:
        dict: {
            'machine_moulds_active': [(machine_name, mould_name, mould_label), ...],  # solid lines
            'machine_moulds_inactive': [(machine_name, mould_name, mould_label), ...],  # dashed lines
            'machine_moulds': [(machine_name, mould_name, mould_label), ...],  # all (for compatibility)
            'mould_components': [(mould_name, component_name), ...]
        }
    """
    with open(file_path, 'r') as f:
        content = f.read()
    
    machine_moulds_active = []  # Solid lines (-->)
    machine_moulds_inactive = []  # Dashed lines (-.->)
    mould_components = []
    
    # First pass: Extract component and mould definitions to map IDs to full names
    # Components are defined like: P13[/"13.5g Preform"/] or SP1(["55ml MP Bottle from 13.5g"])
    component_id_to_name = {}
    
    # Pattern for preforms: ComponentID[/"Component Name"/]
    preform_pattern = r'(\w+)\[/"([^"]+)"\/\]'
    for match in re.finditer(preform_pattern, content):
        component_id, component_name = match.groups()
        component_id_to_name[component_id] = component_name.strip()
    
    # Pattern for products: ComponentID(["Component Name"])
    product_pattern = r'(\w+)\(\["([^"]+)"\]\)'
    for match in re.finditer(product_pattern, content):
        component_id, component_name = match.groups()
        component_id_to_name[component_id] = component_name.strip()
    
    # Extract machine definitions from {{"..."}} format (e.g., SBM1{{"SM1"}}, IM10{{"IM10"}})
    # This helps us identify which IDs are machines vs moulds
    machine_ids_from_definitions = set()
    machine_definition_pattern = r'(\w+)\{\{"([^"]+)"\}\}'
    for match in re.finditer(machine_definition_pattern, content):
        machine_id, machine_label = match.groups()
        # Check if this ID is in our machine name map
        if machine_id in MACHINE_NAME_MAP:
            machine_ids_from_definitions.add(machine_id)
    
    # Moulds are defined like: M13[["13.5g Mould"]] or DI7[["Jar Container Nat | mould 1/2 | Hot Runner"]]
    # Note: Labels may contain HTML tags like <br>, so we need to match until the closing "]]
    mould_id_to_name = {}
    # Pattern: MouldID[["Label with possible <br> tags"]]
    # Match: ID, then [[" then everything until "]]
    mould_pattern = r'(\w+)\[\["([^"]+)"\]\]'
    for match in re.finditer(mould_pattern, content):
        mould_id, mould_label = match.groups()
        # Skip if this is actually a machine ID (from machine definitions)
        if mould_id in machine_ids_from_definitions or mould_id in MACHINE_NAME_MAP:
            continue  # This is a machine, not a mould
        # Keep the label as-is (including HTML tags like <br>)
        mould_id_to_name[mould_id] = mould_label.strip()
    
    # Track current machine context (for continuation lines)
    current_machine = None
    
    # Pattern to match: Machine --> Mould or Machine -.-> Mould
    # Examples:
    #   IM10{{IM10}}:::machine --> M13[[13.5g Mould]]:::mould
    #   IM10 --> M20[[20g Mould]]:::mould (continuation line)
    #   IM4 -.-> DI28 & DI30 (dashed line with multiple targets)
    #   BM1{{BM1}}:::machine --> EBM1[[125ML Rambo Powder]]:::mould
    
    # Pattern for machine -> mould with wrapper: Machine{{...}} --> Mould[[...]]
    machine_mould_pattern_with_wrapper = r'(\w+)\{\{([^}]+)\}\}[^>]*(--?>|-.->)\s*(.+)'
    # Pattern for continuation lines: MachineName --> Mould[[...]] or MachineName --> M1 & M2 & M3
    # Changed [^&]+ to .+ to capture all targets including multiple & separated ones
    machine_mould_pattern_continuation = r'^(\s*)(\w+)\s*(--?>|-.->)\s*(.+)'
    
    for line in content.split('\n'):
        # Skip comment lines
        if line.strip().startswith('//') or line.strip().startswith('#'):
            continue
        
        # Skip classDef lines and other non-connection lines
        if 'classDef' in line or line.strip().startswith('---') or 'config:' in line or 'flowchart' in line or 'subgraph' in line or 'end' in line:
            continue
        
        is_dashed = '-.->' in line or '-.->' in line
        is_solid = '-->' in line and not is_dashed
        
        # Match machine -> mould relationships (with {{}} wrapper)
        matches = re.findall(machine_mould_pattern_with_wrapper, line)
        for match in matches:
            machine_id, machine_label, line_type, targets = match
            machine_name = MACHINE_NAME_MAP.get(machine_id, machine_id)
            current_machine = machine_name  # Update context
            
            # Handle multiple targets with & (e.g., "M13 & M18 & M20")
            target_moulds = [t.strip() for t in targets.split('&')]
            for target in target_moulds:
                # Extract mould ID and label from target
                # Pattern: M13[[13.5g Mould]] or just M13
                mould_match = re.match(r'(\w+)(?:\[\["([^"]+)"\]\])?', target.strip())
                if mould_match:
                    mould_id = mould_match.group(1)
                    mould_label = mould_match.group(2) if mould_match.group(2) else None
                    
                    # Skip if this is a machine ID, not a mould ID
                    if mould_id in MACHINE_NAME_MAP or mould_id in machine_ids_from_definitions:
                        continue  # This is a machine, not a mould - skip machine-mould relationship
                    
                    # Skip if this is a component ID, not a mould ID
                    if mould_id in component_id_to_name:
                        continue  # This is a component, not a mould - skip machine-mould relationship
                    
                    # Use the label directly as the name, or look it up from our mapping
                    if mould_label:
                        mould_name = mould_label
                    else:
                        # Look up from mould_id_to_name mapping (created from definitions)
                        mould_name = mould_id_to_name.get(mould_id, mould_id)
                    
                    if is_solid:
                        machine_moulds_active.append((machine_name, mould_name, mould_label or mould_name))
                    elif is_dashed:
                        machine_moulds_inactive.append((machine_name, mould_name, mould_label or mould_name))
        
        # Match continuation lines: MachineName --> Mould[[...]] or MachineName --> M1 & M2
        continuation_matches = re.findall(machine_mould_pattern_continuation, line)
        for match in continuation_matches:
            indent, potential_machine, line_type, targets = match
            is_dashed_cont = '-.->' in line_type or '-.->' in line_type
            is_solid_cont = '-->' in line_type and not is_dashed_cont
            
            # Check if this is a machine name (in our map) or continuation of previous
            if potential_machine in MACHINE_NAME_MAP:
                # This is a new machine line
                machine_name = MACHINE_NAME_MAP.get(potential_machine, potential_machine)
                current_machine = machine_name
            elif current_machine:
                # Use current machine context
                machine_name = current_machine
            else:
                # Skip if we don't have context
                continue
            
            # Handle multiple targets with &
            target_moulds = [t.strip() for t in targets.split('&')]
            for target in target_moulds:
                mould_match = re.match(r'(\w+)(?:\[\["([^"]+)"\]\])?', target.strip())
                if mould_match:
                    mould_id = mould_match.group(1)
                    mould_label = mould_match.group(2) if mould_match.group(2) else None
                    
                    # Skip if this is a machine ID, not a mould ID
                    if mould_id in MACHINE_NAME_MAP or mould_id in machine_ids_from_definitions:
                        continue  # This is a machine, not a mould - skip machine-mould relationship
                    
                    # Skip if this is a component ID, not a mould ID
                    if mould_id in component_id_to_name:
                        continue  # This is a component, not a mould - skip machine-mould relationship
                    
                    # Use the label directly as the name, or look it up from our mapping
                    if mould_label:
                        mould_name = mould_label
                    else:
                        # Look up from mould_id_to_name mapping (created from definitions)
                        mould_name = mould_id_to_name.get(mould_id, mould_id)
                    
                    if is_solid_cont:
                        machine_moulds_active.append((machine_name, mould_name, mould_label or mould_name))
                    elif is_dashed_cont:
                        machine_moulds_inactive.append((machine_name, mould_name, mould_label or mould_name))
        
        # Match mould -> component/product relationships
        # New flowchart format: Mould --> Component or Mould -.-> Component (both solid and dashed lines)
        # Examples:
        #   M13 --> P13
        #   M18 -.-> P18
        #   SM1 --> SP1
        #   DI7 --> DPI2
        #   M13[[13.5g Mould]] --> P13[/13.5g Preform/]
        #   SM1[[Miss Paris 55]] --> SP1([55ml MP Bottle from 13.5g])
        
        # Pattern 1: Simple format - MouldID --> ComponentID or MouldID -.-> ComponentID (e.g., "M13 --> P13" or "M18 -.-> P18")
        simple_pattern = r'^(\s*)(\w+)\s*(--?>|-.->)\s*(\w+)\s*$'
        simple_match = re.match(simple_pattern, line.strip())
        if simple_match:
            mould_id = simple_match.group(2)
            component_id = simple_match.group(4)
            # Check if these are valid IDs (not machines, which we've already processed)
            # Moulds typically start with M, SM, DI, EBM, etc.
            # Components typically start with P, SP, EP, DPI, etc.
            if mould_id not in MACHINE_NAME_MAP and component_id not in MACHINE_NAME_MAP:
                # Skip if mould_id is a machine (from definitions)
                if mould_id not in machine_ids_from_definitions:
                    # Look up component name from our mapping
                    component_name = component_id_to_name.get(component_id, component_id)
                    # Look up mould name from our mapping (use label as name)
                    mould_name = mould_id_to_name.get(mould_id, mould_id)
                    mould_components.append((mould_name, component_name))
        
        # Pattern 2: With labels - MouldID[["Label"]] --> ComponentID([...]) or MouldID[["Label"]] -.-> ComponentID([...])
        # Pattern for products: MouldID[["Label"]] --> ComponentID([...]) or MouldID[["Label"]] -.-> ComponentID([...])
        mould_product_pattern = r'(\w+)(?:\[\["([^"]+)"\]\])?\s*(--?>|-.->)\s*(\w+)\(\["([^"]+)"\]\)'
        matches = re.findall(mould_product_pattern, line)
        for match in matches:
            mould_id, mould_label, line_type, component_id, component_label = match
            # Skip if mould_id is a machine (from definitions)
            if mould_id not in machine_ids_from_definitions:
                # Use the label directly as the name (e.g., "13.5g Mould" not "M13_13.5g_Mould")
                mould_name = mould_label.strip() if mould_label else mould_id_to_name.get(mould_id, mould_id)
                # Strip brackets if present: [55ml MP Bottle] -> 55ml MP Bottle
                component_name = component_label.strip().strip('[]').strip()
                mould_components.append((mould_name, component_name))
        
        # Pattern for preforms: MouldID[["Label"]] --> ComponentID[/.../] or MouldID[["Label"]] -.-> ComponentID[/.../]
        mould_preform_pattern = r'(\w+)(?:\[\["([^"]+)"\]\])?\s*(--?>|-.->)\s*(\w+)\[/"([^"]+)"\/\]'
        matches = re.findall(mould_preform_pattern, line)
        for match in matches:
            mould_id, mould_label, line_type, component_id, component_label = match
            # Skip if mould_id is a machine (from definitions)
            if mould_id not in machine_ids_from_definitions:
                # Use the label directly as the name
                mould_name = mould_label.strip() if mould_label else mould_id_to_name.get(mould_id, mould_id)
                component_name = component_label.strip()
                mould_components.append((mould_name, component_name))
        
        # Pattern 3: Handle cases where mould is defined with label but component is simple ID
        # e.g., "M13[[13.5g Mould]] --> P13" or "M18[[18g Mould]] -.-> P18"
        mould_to_simple_pattern = r'(\w+)\[\["([^"]+)"\]\]\s*(--?>|-.->)\s*(\w+)(?!\()(?!\[)'
        matches = re.findall(mould_to_simple_pattern, line)
        for match in matches:
            mould_id, mould_label, line_type, component_id = match
            if component_id not in MACHINE_NAME_MAP and mould_id not in machine_ids_from_definitions:
                # Use the label directly as the name
                mould_name = mould_label.strip()
                # Look up component name from mapping
                component_name = component_id_to_name.get(component_id, component_id)
                mould_components.append((mould_name, component_name))
    
    # Handle SBM_FLEET expansion (SBM2-SBM6)
    def expand_sbm_fleet(items):
        expanded = []
        for machine_name, mould_name, mould_label in items:
            if machine_name == 'SBM_FLEET':
                # Expand to individual SBM machines
                for sbm_num in range(2, 7):  # SBM2 to SBM6
                    expanded.append((f'SBM{sbm_num}', mould_name, mould_label))
            else:
                expanded.append((machine_name, mould_name, mould_label))
        return expanded
    
    expanded_active = expand_sbm_fleet(machine_moulds_active)
    expanded_inactive = expand_sbm_fleet(machine_moulds_inactive)
    expanded_all = expanded_active + expanded_inactive
    
    return {
        'machine_moulds_active': expanded_active,  # Solid lines (active assignments)
        'machine_moulds_inactive': expanded_inactive,  # Dashed lines (compatible but inactive)
        'machine_moulds': expanded_all,  # All (for backward compatibility)
        'mould_components': mould_components,
        'mould_id_to_name': mould_id_to_name,  # Mapping of short IDs to full names
        'component_id_to_name': component_id_to_name  # Mapping of component IDs to full names
    }


def get_or_create_machine(session: Session, name: str) -> Machine:
    """Get existing machine or create a new one with defaults."""
    machine = session.query(Machine).filter_by(name=name).first()
    if machine:
        return machine
    
    # Determine machine type from name
    if name.startswith('IM'):
        machine_type = MachineType.INJECTOR
        # IM1 and IM10 are preform injectors (need thermal model)
        if name in ['IM1', 'IM10']:
            requires_heating = True
            preheat_target_temp = 220.0
            heat_rate = 0.917  # 220°C / 240 min = 4hr cold start
            decay_rate = 0.10
            electronic_wait_minutes = 40.0
        else:
            requires_heating = False
            preheat_target_temp = 0.0
            heat_rate = 0.0
            decay_rate = 0.0
            electronic_wait_minutes = 30.0
    elif name.startswith('SBM') or name.startswith('SM'):
        machine_type = MachineType.STRETCHER
        requires_heating = False
        preheat_target_temp = 0.0
        heat_rate = 0.0
        decay_rate = 0.0
        electronic_wait_minutes = 0.0
    elif name.startswith('BM'):
        machine_type = MachineType.BLOW
        requires_heating = False
        preheat_target_temp = 0.0
        heat_rate = 0.0
        decay_rate = 0.0
        electronic_wait_minutes = 0.0
    else:
        # Default to INJECTOR
        machine_type = MachineType.INJECTOR
        requires_heating = False
        preheat_target_temp = 0.0
        heat_rate = 0.0
        decay_rate = 0.0
        electronic_wait_minutes = 40.0
    
    # Default cycle time (should be updated from actual data)
    cycle_time_seconds = 18.0
    
    machine = Machine(
        name=name,
        machine_type=machine_type,
        cycle_time_seconds=cycle_time_seconds,
        electronic_wait_minutes=electronic_wait_minutes,
        requires_heating=requires_heating,
        preheat_target_temp=preheat_target_temp,
        heat_rate=heat_rate,
        decay_rate=decay_rate
    )
    session.add(machine)
    session.flush()
    return machine


def get_or_create_mould(session: Session, name: str, description: str = None, short_id: str = None) -> Mould:
    """Get existing mould or create a new one with defaults."""
    mould = session.query(Mould).filter_by(name=name).first()
    if mould:
        return mould
    
    # Default cavitation (should be updated from actual data)
    cavitation = 1
    
    # Try to detect runner type from description
    runner_type = None
    is_hot_runner = False
    mould_group = None
    copy_number = None
    
    if description:
        desc_lower = description.lower()
        if 'hot runner' in desc_lower or 'hot-runner' in desc_lower:
            runner_type = RunnerType.HOT_RUNNER
            is_hot_runner = True
        elif 'cold runner' in desc_lower or 'cold-runner' in desc_lower:
            runner_type = RunnerType.COLD_RUNNER
            is_hot_runner = False
        
        # Parse cycle time from description
        # Pattern: "cycle time 23s" or "cycle time 18.0s" or "cycle time 18.5s"
        cycle_time_seconds = None
        import re
        cycle_time_pattern = r'cycle\s+time\s+([\d.]+)\s*s'
        cycle_match = re.search(cycle_time_pattern, desc_lower)
        if cycle_match:
            try:
                cycle_time_seconds = float(cycle_match.group(1))
            except:
                pass
        
        # Parse mould group and copy number from patterns like:
        # "mould 1/3", "mould 2/3", "mould 3/3", "mould 1/2", "mould 2/2", "mould 1/1"
        # Pattern: "mould X/Y" where X is copy number, Y is total copies
        mould_pattern = r'mould\s+(\d+)/(\d+)'
        match = re.search(mould_pattern, desc_lower)
        if match:
            copy_num = int(match.group(1))
            total_copies = int(match.group(2))
            copy_number = copy_num
            
            # Extract group name from description (everything before "| mould")
            # Examples:
            # "Spout Red Cover| mould 1/3" -> "Spout Red Cover"
            # "Over Cap 52mm | mould 1/2" -> "Over Cap 52mm"
            group_match = re.match(r'^([^|]+)', description)
            if group_match:
                mould_group = group_match.group(1).strip()
            else:
                # Fallback: use description without the mould part
                mould_group = re.sub(r'\s*\|\s*mould\s+\d+/\d+.*', '', description).strip()
        else:
            # Single copy mould (mould 1/1 or no mould notation)
            # Use description as group name for consistency
            group_match = re.match(r'^([^|]+)', description)
            if group_match:
                mould_group = group_match.group(1).strip()
            else:
                mould_group = description.strip()
            copy_number = 1  # Default to 1 for single copies
    
    # Known hot runner moulds from documentation:
    # DI7 (Jar Container), DI26 (Stick Fresh Cover), DI1/DI28/DI30 (Spout Red Cover),
    # DI2/D20 (Over Cap 52mm)
    known_hot_runner_names = ['DI7', 'DI26', 'DI1', 'DI28', 'DI30', 'DI2', 'D20']
    if any(name.startswith(hr_name) for hr_name in known_hot_runner_names):
        is_hot_runner = True
        if runner_type is None:
            runner_type = RunnerType.HOT_RUNNER
    
    # Known mould groups from documentation:
    # If we can't parse from description, try to infer from name patterns
    if not mould_group:
        if name.startswith('DI1') or name.startswith('DI28') or name.startswith('DI30'):
            mould_group = "Spout Red Cover"
        elif name.startswith('DI2') or name.startswith('D20'):
            mould_group = "Over Cap 52mm"
        elif name.startswith('DI3') or name.startswith('D28'):
            mould_group = "Tamper Proof Cap"
        elif name.startswith('DI8'):
            mould_group = "Inner Plug 21mm"
        else:
            # Default: use name as group (single copy)
            mould_group = name
            copy_number = 1
    
    mould = Mould(
        name=name,
        cavitation=cavitation,
        runner_type=runner_type,
        is_hot_runner=is_hot_runner,
        mould_group=mould_group,
        copy_number=copy_number
    )
    session.add(mould)
    session.flush()
    return mould


def seed_database(session: Session, mermaid_file: str = 'production_flow.txt'):
    """
    Seed database from Mermaid graph.
    
    Args:
        session: SQLAlchemy session
        mermaid_file: Path to Mermaid graph file
    """
    print(f"Parsing Mermaid graph from {mermaid_file}...")
    parsed = parse_mermaid_graph(mermaid_file)
    
    print(f"Found {len(parsed['machine_moulds'])} machine-mould relationships")
    print(f"Found {len(parsed['mould_components'])} mould-component relationships")
    
    # Track what we're creating
    machines_created = set()
    moulds_created = set()
    machine_moulds_created = 0
    
    # First, create ALL moulds that are defined in the Mermaid file (from mould_id_to_name mapping)
    # This ensures all moulds exist before we try to create relationships
    mould_id_to_name = parsed.get('mould_id_to_name', {})
    component_id_to_name = parsed.get('component_id_to_name', {})
    
    for mould_id, mould_label in mould_id_to_name.items():
        # Skip if this is actually a component ID
        if mould_id in component_id_to_name:
            continue
        # Create the mould with its descriptive name
        get_or_create_mould(session, mould_label, mould_label, short_id=mould_id)
    
    session.commit()
    
    # Process ALL machine-mould relationships (both active and inactive)
    # This creates MachineMould compatibility records
    all_machine_moulds = parsed['machine_moulds_active'] + parsed['machine_moulds_inactive']
    for machine_name, mould_name, mould_label in all_machine_moulds:
        # Check if machine exists before creating
        existing_machine = session.query(Machine).filter_by(name=machine_name).first()
        if not existing_machine:
            machines_created.add(machine_name)
        
        machine = get_or_create_machine(session, machine_name)
        
        # Check if mould exists before creating
        existing_mould = session.query(Mould).filter_by(name=mould_name).first()
        if not existing_mould:
            moulds_created.add(mould_name)
        
        mould = get_or_create_mould(session, mould_name, mould_label)
        
        # Check if MachineMould relationship already exists
        existing = session.query(MachineMould).filter_by(
            machine_id=machine.id,
            mould_id=mould.id
        ).first()
        
        if not existing:
            session.add(MachineMould(machine_id=machine.id, mould_id=mould.id))
            machine_moulds_created += 1
    
    session.commit()
    
    # Process ACTIVE assignments (solid lines) - create MouldAssignment records
    assignments_created = 0
    for machine_name, mould_name, mould_label in parsed['machine_moulds_active']:
        machine = session.query(Machine).filter_by(name=machine_name).first()
        mould = session.query(Mould).filter_by(name=mould_name).first()
        
        if machine and mould:
            # Deactivate any existing assignments for this machine
            existing_assignments = session.query(MouldAssignment).filter_by(
                machine_id=machine.id, is_active=True
            ).all()
            for assignment in existing_assignments:
                assignment.is_active = False
                assignment.unassigned_at = datetime.utcnow()
            
            # Create new active assignment
            assignment = MouldAssignment(
                machine_id=machine.id,
                mould_id=mould.id,
                is_active=True,
                assigned_at=datetime.utcnow()
            )
            session.add(assignment)
            assignments_created += 1
    
    session.commit()
    
    # Process mould-component relationships (products from Mermaid graph)
    components_created = set()
    component_moulds_created = 0
    
    for mould_name, component_name in parsed['mould_components']:
        # Find the mould by exact name (mould_name is now the descriptive label like "13.5g Mould")
        mould = session.query(Mould).filter_by(name=mould_name).first()
        
        if not mould:
            print(f"Warning: Mould '{mould_name}' not found for component '{component_name}'. Skipping.")
            continue
        
        # Find component ID from the mapping (we need to reverse lookup)
        component_id = None
        for cid, cname in component_id_to_name.items():
            if cname == component_name:
                component_id = cid
                break
        
        # Check if component exists, create if not
        component = session.query(Component).filter_by(name=component_name).first()
        if not component:
            # Determine if this is an intermediate component (preform) or final product
            # Preforms are typically named like "13.5g Preform", "20g Preform", etc.
            is_intermediate = 'preform' in component_name.lower() or 'Preform' in component_name
            
            component = Component(
                name=component_name,
                demand=0.0,  # Demand will be set by user in UI
                is_intermediate=is_intermediate,
                initial_stock=10000.0 if is_intermediate else 0.0  # Preforms start with WIP buffer
            )
            session.add(component)
            session.flush()
            components_created.add(component_name)
        
        # Create ComponentMould relationship if it doesn't exist
        existing = session.query(ComponentMould).filter_by(
            component_id=component.id,
            mould_id=mould.id
        ).first()
        
        if not existing:
            session.add(ComponentMould(component_id=component.id, mould_id=mould.id))
            component_moulds_created += 1
    
    session.commit()
    
    # Create ComponentProcess for INJECTION_STRETCH (preform -> stretch bottle) so simulation can assign moulds and credit production
    import re
    import json
    process_flows_created = 0
    # Map: preform component_id -> injection_mould_id (mould that produces this preform)
    injection_mould_by_preform = {}
    for comp in session.query(Component).filter_by(is_intermediate=True).all():
        cm = session.query(ComponentMould).filter_by(component_id=comp.id).first()
        if cm:
            injection_mould_by_preform[comp.id] = cm.mould_id
    # For each final component linked to a stretch mould (SM* style), infer preform from name "X from 13.5g" -> 13.5g Preform
    for comp in session.query(Component).filter_by(is_intermediate=False).all():
        if session.query(ComponentProcess).filter_by(component_id=comp.id).first():
            continue
        cm = session.query(ComponentMould).filter_by(component_id=comp.id).first()
        if not cm:
            continue
        stretch_mould_id = cm.mould_id
        # Match "from 13.5g", "from 20g", "from 37g", etc.
        match = re.search(r'\s+from\s+(\d+\.?\d*)g\s*', comp.name, re.IGNORECASE)
        if not match:
            continue
        weight = match.group(1)
        # Match preform by weight (e.g. "13.5g Preform", "18g Preform Component")
        preform = session.query(Component).filter(
            Component.is_intermediate == True,
            Component.name.ilike(f'{weight}g%')
        ).first()
        if not preform or preform.id not in injection_mould_by_preform:
            continue
        injection_mould_id = injection_mould_by_preform[preform.id]
        proc = ComponentProcess(
            component_id=comp.id,
            process_type=ProcessType.INJECTION_STRETCH,
            injection_mould_id=injection_mould_id,
            stretch_mould_id=stretch_mould_id,
            allowed_preform_ids=json.dumps([preform.id])
        )
        session.add(proc)
        process_flows_created += 1
    session.commit()
    
    print(f"\n✓ Created {len(machines_created)} new machines")
    print(f"✓ Created {len(moulds_created)} new moulds")
    print(f"✓ Created {machine_moulds_created} machine-mould relationships")
    print(f"✓ Created {len(components_created)} new components")
    print(f"✓ Created {component_moulds_created} component-mould relationships")
    print("\nNote: Cycle times, cavitation, demand values, and other parameters should be updated from actual production data.")


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Seed database from Mermaid factory graph')
    parser.add_argument(
        '--database-url',
        type=str,
        default='postgresql://localhost/markov_chains',
        help='PostgreSQL connection string'
    )
    parser.add_argument(
        '--mermaid-file',
        type=str,
        default='production_flow.txt',
        help='Path to Mermaid graph file'
    )
    
    args = parser.parse_args()
    
    engine = create_database_engine(args.database_url)
    session = get_session(engine)
    
    try:
        seed_database(session, args.mermaid_file)
        print("\n✓ Database seeding complete!")
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
        session.rollback()
        sys.exit(1)
    finally:
        session.close()

