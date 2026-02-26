"""
Export database to Mermaid graph format (flowchart LR).
"""
from sqlalchemy.orm import Session
from models import (
    Machine, Mould, Component, MachineMould, ComponentMould, ComponentProcess,
    MachineType, ProcessType, RunnerType, MouldAssignment
)
import re


def _get_node_id(component: 'Component' = None, name: str = None) -> str:
    """
    Get a valid Mermaid node ID from a component or name.
    
    Mermaid node IDs must:
    - Start with a letter or underscore
    - Contain only alphanumeric, underscores, and hyphens
    """
    name_to_use = component.name if component else (name or 'Node')
    
    if not name_to_use:
        return 'Node'
    
    # If name already starts with letter/underscore and contains only valid chars, use it directly
    if name_to_use[0].isalpha() or name_to_use[0] == '_':
        if re.match(r'^[a-zA-Z0-9_-]+$', name_to_use):
            return name_to_use
    
    # Otherwise, sanitize it
    sanitized = re.sub(r'[^a-zA-Z0-9_-]', '_', name_to_use)
    sanitized = re.sub(r'_+', '_', sanitized)
    sanitized = sanitized.strip('_')
    
    if sanitized:
        if sanitized[0].isdigit():
            sanitized = 'C' + sanitized
        elif not (sanitized[0].isalpha() or sanitized[0] == '_'):
            sanitized = 'C' + sanitized
    else:
        sanitized = 'CNode'
    
    return sanitized


def _extract_mould_id(mould: 'Mould') -> str:
    """Return mould name as the Mermaid node ID."""
    return mould.name if mould else ''


def export_to_mermaid(session: Session) -> str:
    """
    Export current database state to Mermaid graph format (flowchart LR).
    
    Uses MouldAssignment.is_active to determine solid (-->) vs dashed (-.->) lines.
    
    Returns:
        Mermaid graph as string
    """
    lines = []
    
    # Header
    lines.append("---")
    lines.append("config:")
    lines.append("  layout: elk")
    lines.append("---")
    lines.append("flowchart LR")
    
    # Group machines by type
    machines = session.query(Machine).order_by(Machine.name).all()
    injectors = [m for m in machines if m.machine_type == MachineType.INJECTOR]
    stretchers = [m for m in machines if m.machine_type == MachineType.STRETCHER]
    blowers = [m for m in machines if m.machine_type == MachineType.BLOW]
    
    # Get active assignments (ground truth)
    active_assignments = {}
    for assignment in session.query(MouldAssignment).filter_by(is_active=True).all():
        active_assignments[assignment.machine_id] = assignment.mould_id
    
    # Helper: Get all moulds connected to machines in a list
    def get_connected_moulds(machine_list):
        connected = set()
        for machine in machine_list:
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            for mm in machine_moulds:
                connected.add(mm.mould_id)
        return connected
    
    # Helper: Find unconnected moulds in a section
    def get_unconnected_moulds(machine_list, all_moulds_in_section):
        connected = get_connected_moulds(machine_list)
        unconnected = []
        for mould in all_moulds_in_section:
            if mould.id not in connected:
                unconnected.append(mould)
        return unconnected
    
    # Preform Injection subgraph
    # Find machines that produce preforms (intermediate components)
    # Method 1: Find machines with moulds that produce intermediate components
    preform_machine_ids = set()
    preform_moulds = session.query(Mould).join(ComponentMould).join(Component).filter(
        Component.is_intermediate == True
    ).distinct().all()
    for mould in preform_moulds:
        machine_moulds = session.query(MachineMould).filter_by(mould_id=mould.id).all()
        for mm in machine_moulds:
            preform_machine_ids.add(mm.machine_id)
    
    # Method 2: Also check ComponentProcess with INJECTION_STRETCH
    # These processes use injection_mould_id to produce preforms
    injection_stretch_processes = session.query(ComponentProcess).filter_by(
        process_type=ProcessType.INJECTION_STRETCH
    ).all()
    for proc in injection_stretch_processes:
        if proc.injection_mould_id:
            machine_moulds = session.query(MachineMould).filter_by(mould_id=proc.injection_mould_id).all()
            for mm in machine_moulds:
                preform_machine_ids.add(mm.machine_id)
    
    # Get the actual Machine objects
    preform_machines = [m for m in injectors if m.id in preform_machine_ids]
    
    if preform_machines:
        lines.append(" subgraph Preform_Injection[\"Preform Injection\"]")
        
        # Collect unique nodes first
        unique_machines = set()
        unique_moulds = {}  # mould_id -> (mould, label)
        unique_components = {}  # component_id -> (component, is_intermediate)
        
        for machine in preform_machines:
            unique_machines.add(machine)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould and mould.id not in unique_moulds:
                    # Check if this mould name matches a component name (should be component, not mould)
                    matching_component = session.query(Component).filter_by(name=mould.name).first()
                    if matching_component:
                        # This is actually a component, not a mould - add it to components
                        if matching_component.id not in unique_components:
                            unique_components[matching_component.id] = (matching_component, matching_component.is_intermediate)
                    else:
                        # This is a real mould - use simple label (just the mould name/group)
                        simple_label = mould.mould_group if mould.mould_group else mould.name
                        unique_moulds[mould.id] = (mould, simple_label)
                        component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                        for cm in component_moulds:
                            component = session.query(Component).filter_by(id=cm.component_id).first()
                            if component and component.is_intermediate and component.id not in unique_components:
                                unique_components[component.id] = (component, True)
        
        # Don't check for unconnected moulds here - all moulds connected via MachineMould
        # will be shown in the connections section below (either active or inactive)
        # Only truly unconnected moulds (no MachineMould relationships at all) should go to Unknown
        # But for preform injection, we should show all MachineMould connections, not use Unknown
        unconnected = []
        
        # Remove IMUnknown from unique_machines if it was added (we don't want it for preform injection)
        unique_machines = {m for m in unique_machines if m.name != 'IMUnknown'}
        
        # Add ALL preform components to this subgraph (not just those connected to active machines)
        all_preform_components = session.query(Component).filter_by(is_intermediate=True).all()
        for component in all_preform_components:
            if component.id not in unique_components:
                unique_components[component.id] = (component, True)
        
        # Define all nodes once
        for machine in sorted(unique_machines, key=lambda m: m.name):
            if machine.name == 'IMUnknown':
                lines.append(f"        IMUnknown{{{{\"Unknown\"}}}}")
            else:
                lines.append(f"        {machine.name}{{{{\"{machine.name}\"}}}}")
        for mould_id in sorted(unique_moulds.keys()):
            mould, label = unique_moulds[mould_id]
            # Use the base ID (extract from composite name like "P13_P13" -> "P13")
            mould_node_id = _extract_mould_id(mould)
            lines.append(f"        {mould_node_id}[[\"{label}\"]]")
        for component_id in sorted(unique_components.keys()):
            component, _ = unique_components[component_id]
            node_id = _get_node_id(component=component)
            lines.append(f"        {node_id}[/\"{component.name}\"/]")
        
        lines.append("  end")
        
        # Track mould-component connections to avoid duplicates
        preform_mould_component_connections = set()  # (mould_node_id, component_node_id)
        
        # Define connections with assignment awareness
        for machine in preform_machines:
            active_mould_id = active_assignments.get(machine.id)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            
            active_moulds = []
            inactive_moulds = []
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould:
                    if mould.id == active_mould_id:
                        active_moulds.append(mould)
                    else:
                        inactive_moulds.append(mould)
            
            if active_moulds:
                # Filter out moulds that are actually components
                real_active_moulds = [m for m in active_moulds if not session.query(Component).filter_by(name=m.name).first()]
                if real_active_moulds:
                    mould_names = " & ".join([_extract_mould_id(m) for m in real_active_moulds])
                    lines.append(f"    {machine.name} --> {mould_names}")
                    # Add mould-component connections (avoid duplicates)
                    for mould in real_active_moulds:
                        mould_node_id = _extract_mould_id(mould)
                        component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                        for cm in component_moulds:
                            component = session.query(Component).filter_by(id=cm.component_id).first()
                            if component and component.is_intermediate:
                                node_id = _get_node_id(component=component)
                                connection_key = (mould_node_id, node_id)
                                if connection_key not in preform_mould_component_connections:
                                    preform_mould_component_connections.add(connection_key)
                                    lines.append(f"    {mould_node_id} --> {node_id}")
            
            if inactive_moulds:
                # Filter out moulds that are actually components
                real_inactive_moulds = [m for m in inactive_moulds if not session.query(Component).filter_by(name=m.name).first()]
                if real_inactive_moulds:
                    mould_names = " & ".join([_extract_mould_id(m) for m in real_inactive_moulds])
                    lines.append(f"    {machine.name} -.-> {mould_names}")
                    # Add mould-component connections (avoid duplicates)
                    for mould in real_inactive_moulds:
                        mould_node_id = _extract_mould_id(mould)
                        component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                        for cm in component_moulds:
                            component = session.query(Component).filter_by(id=cm.component_id).first()
                            if component and component.is_intermediate:
                                node_id = _get_node_id(component=component)
                                connection_key = (mould_node_id, node_id)
                                if connection_key not in preform_mould_component_connections:
                                    preform_mould_component_connections.add(connection_key)
                                    lines.append(f"    {mould_node_id} --> {node_id}")
        
        # Don't connect preform moulds to Unknown - all should be connected to their machines
        # (either active or inactive connections are shown above)
    
    # Stretch Blow Moulding subgraph
    if stretchers:
        lines.append(" subgraph SBM_Stage[\"Stretch Blow Moulding\"]")
        
        # Group stretcher machines into SBM_FLEET (like original)
        lines.append("        SBM_FLEET{{\"SBM FLEET SM1-SM6\"}}")
        
        # Get ALL SM moulds - moulds that match SM pattern (stretch blow moulds)
        # SM moulds are specifically stretch blow moulds, NOT DI or EBM moulds
        all_moulds = session.query(Mould).all()
        sm_moulds = []
        sm_mould_ids = set()
        
        for mould in all_moulds:
            mould_short_id = _extract_mould_id(mould)
            # SM moulds start with "SM" or match specific SM patterns
            # Exclude DI and EBM moulds explicitly
            is_di_mould = mould_short_id.startswith('DI') or mould_short_id.startswith('D')
            is_ebm_mould = mould_short_id.startswith('EBM')
            
            if is_di_mould or is_ebm_mould:
                continue
            
            # Check if mould name suggests it's an SM mould (stretch blow mould)
            is_sm_mould = (
                mould_short_id.startswith('SM') or
                (mould.name.startswith('Miss Paris') and 'Cover' not in mould.name and 'cover' not in mould.name) or
                mould.name.startswith('Blue Solo') or
                ('Sanitizer' in mould.name and '100ml' in mould.name) or
                (mould.name.startswith('Septol') and 'Cover' not in mould.name and 'ml' not in mould.name.lower() and 'L' not in mould.name) or
                (mould.name.startswith('Room Fresh') and 'Blow' not in mould.name) or
                (mould.name.startswith('Hand Wash') and 'Cover' not in mould.name) or
                mould.name.startswith('Mr.Kleen') or
                mould.name.startswith('Biotol') or
                'Kickoff' in mould.name or
                'Kicckoff' in mould.name or
                ('Rambo' in mould.name and 'Cover' not in mould.name) or
                'Bottle Mould' in mould.name
            )
            
            if is_sm_mould:
                if mould.id not in sm_mould_ids:
                    sm_moulds.append(mould)
                    sm_mould_ids.add(mould.id)
        
        # Get ALL SP products - products that match SP pattern (stretch blow products)
        # SP products are produced by SM moulds, NOT DPI or EP products
        all_products = session.query(Component).filter_by(is_intermediate=False).all()
        sp_products = []
        sp_product_ids = set()
        
        # First, get products produced by SM moulds
        for mould in sm_moulds:
            component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
            for cm in component_moulds:
                component = session.query(Component).filter_by(id=cm.component_id).first()
                if component and not component.is_intermediate:
                    if component.id not in sp_product_ids:
                        sp_products.append(component)
                        sp_product_ids.add(component.id)
        
        # Also get SP products by name pattern (those that start with number and contain ml/MP/Bottle/Solo/TP)
        for product in all_products:
            if product.id in sp_product_ids:
                continue
            
            product_short_id = _get_node_id(component=product)
            # Exclude DPI and EP products
            is_dpi_product = product_short_id.startswith('DPI')
            is_ep_product = product_short_id.startswith('EP')
            
            if is_dpi_product or is_ep_product:
                continue
            
            # SP products typically start with a number and contain "ml" or "MP" or "Bottle" or "TP"
            is_sp_product = (
                product.name[0].isdigit() and (
                    'ml' in product.name.lower() or 
                    'MP' in product.name or 
                    'Bottle' in product.name or
                    'Solo' in product.name
                )
            ) or ('TP' in product.name and product.name[0].isdigit())  # TP products like "250ml TP Biotol"
            
            if is_sp_product:
                sp_products.append(product)
                sp_product_ids.add(product.id)
        
        # Define all nodes - interleave products and moulds (like original: SP1, SM1, SP2, SM2, etc.)
        # Create a mapping of products to their moulds
        product_mould_map = {}  # product_id -> mould
        for mould in sm_moulds:
            component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
            for cm in component_moulds:
                component = session.query(Component).filter_by(id=cm.component_id).first()
                if component and not component.is_intermediate and component.id in [p.id for p in sp_products]:
                    product_mould_map[component.id] = mould
        
        # Sort products by their short ID (SP1, SP2, etc.)
        def get_sp_number(product):
            node_id = _get_node_id(component=product)
            if node_id.startswith('SP'):
                try:
                    return int(node_id[2:])
                except:
                    return 999
            return 999
        
        sorted_sp = sorted(sp_products, key=get_sp_number)
        
        # Output interleaved: for each product, output product then its mould
        used_moulds = set()
        for product in sorted_sp:
            node_id = _get_node_id(component=product)
            lines.append(f"        {node_id}([\"{product.name}\"])")
            # Find and output the corresponding mould
            if product.id in product_mould_map:
                mould = product_mould_map[product.id]
                if mould.id not in used_moulds:
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    mould_node_id = _extract_mould_id(mould)
                    lines.append(f"        {mould_node_id}[[\"{simple_label}\"]]")
                    used_moulds.add(mould.id)
        
        # Output any remaining SM moulds that don't have products
        for mould in sorted(sm_moulds, key=lambda m: _extract_mould_id(m)):
            if mould.id not in used_moulds:
                simple_label = mould.mould_group if mould.mould_group else mould.name
                mould_node_id = _extract_mould_id(mould)
                lines.append(f"        {mould_node_id}[[\"{simple_label}\"]]")
        
        lines.append("  end")
        
        # Connections - preforms to SBM_FLEET (like original)
        preform_components = session.query(Component).filter_by(is_intermediate=True).all()
        if preform_components:
            for preform in preform_components:
                preform_id = _get_node_id(component=preform)
                lines.append(f"    {preform_id} ==> SBM_FLEET")
        
        # SBM_FLEET to all SM moulds (like original) - single line with all moulds
        # Sort to match original order: SM1-SM14, SM16, SM15, SM17-SM25
        if sm_moulds:
            def sort_sm_moulds(mould):
                mould_id = _extract_mould_id(mould)
                if not mould_id.startswith('SM'):
                    return (999, mould_id)  # Put non-SM at end
                try:
                    num = int(mould_id[2:])  # Extract number after "SM"
                    # Special case: SM16 comes before SM15 in original
                    if num == 15:
                        return (16, mould_id)  # Put SM15 after SM16
                    elif num == 16:
                        return (15, mould_id)  # Put SM16 before SM15
                    else:
                        return (num, mould_id)
                except:
                    return (999, mould_id)
            
            sorted_sm = sorted(sm_moulds, key=sort_sm_moulds)
            mould_names = " & ".join([_extract_mould_id(m) for m in sorted_sm])
            lines.append(f"    SBM_FLEET --> {mould_names}")
        
        # SM moulds to SP products (like original - all connections shown)
        for mould in sorted(sm_moulds, key=lambda m: _extract_mould_id(m)):
            component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
            for cm in component_moulds:
                component = session.query(Component).filter_by(id=cm.component_id).first()
                if component and not component.is_intermediate and component.id in [p.id for p in sp_products]:
                    node_id = _get_node_id(component=component)
                    mould_node_id = _extract_mould_id(mould)
                    # Check if it should be dashed (SM14 -.-> SP14 in original)
                    if mould_node_id == 'SM14':
                        lines.append(f"    {mould_node_id} -.-> {node_id}")
                    else:
                        lines.append(f"    {mould_node_id} --> {node_id}")
        
    
    # Extrusion Blow Moulding subgraph
    if blowers:
        lines.append(" subgraph EBM_Stage[\"Extrusion Blow Moulding\"]")
        
        # Collect ONLY EBM moulds and EP products (exclude SM and DI moulds)
        unique_machines = set()
        unique_moulds = {}  # mould_id -> (mould, label)
        unique_components = {}  # component_id -> (component, is_intermediate)
        
        for machine in blowers:
            unique_machines.add(machine)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould and mould.id not in unique_moulds:
                    mould_short_id = _extract_mould_id(mould)
                    # Only include EBM moulds (start with "EBM")
                    if not mould_short_id.startswith('EBM'):
                        continue
                    
                    # Use simple label (just the mould name/group, not formatted)
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    unique_moulds[mould.id] = (mould, simple_label)
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component and not component.is_intermediate:
                            # Only include EP products (start with "EP")
                            node_id = _get_node_id(component=component)
                            if node_id.startswith('EP'):
                                unique_components[component.id] = (component, False)
        
        # Get all EBM moulds and EP products that exist (even if not connected)
        all_ebm_moulds = session.query(Mould).all()
        for mould in all_ebm_moulds:
            mould_short_id = _extract_mould_id(mould)
            if mould_short_id.startswith('EBM') and mould.id not in unique_moulds:
                simple_label = mould.mould_group if mould.mould_group else mould.name
                unique_moulds[mould.id] = (mould, simple_label)
                # Get products from this mould
                component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                for cm in component_moulds:
                    component = session.query(Component).filter_by(id=cm.component_id).first()
                    if component and not component.is_intermediate:
                        node_id = _get_node_id(component=component)
                        if node_id.startswith('EP'):
                            unique_components[component.id] = (component, False)
        
        # Get all EP products
        all_products = session.query(Component).filter_by(is_intermediate=False).all()
        for product in all_products:
            node_id = _get_node_id(component=product)
            if node_id.startswith('EP') and product.id not in unique_components:
                unique_components[product.id] = (product, False)
        
        # Check for unconnected EBM moulds only
        all_ebm_moulds_filtered = [m for m in all_ebm_moulds if _extract_mould_id(m).startswith('EBM')]
        unconnected = get_unconnected_moulds(blowers, all_ebm_moulds_filtered)
        if unconnected:
            unknown_machine = type('obj', (object,), {'name': 'BMUnknown', 'id': -1})()
            unique_machines.add(unknown_machine)
            # Add unconnected EBM moulds to unique_moulds if not already there
            for mould in unconnected:
                if mould.id not in unique_moulds:
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    unique_moulds[mould.id] = (mould, simple_label)
        
        # Define all nodes - products first, then moulds, then machines (like original)
        for component_id in sorted(unique_components.keys()):
            component, _ = unique_components[component_id]
            node_id = _get_node_id(component=component)
            lines.append(f"        {node_id}([\"{component.name}\"])")
        for mould_id in sorted(unique_moulds.keys()):
            mould, label = unique_moulds[mould_id]
            mould_node_id = _extract_mould_id(mould)
            lines.append(f"        {mould_node_id}[[\"{label}\"]]")
        for machine in sorted(unique_machines, key=lambda m: m.name):
            if machine.name == 'BMUnknown':
                lines.append(f"        BMUnknown{{{{\"Unknown\"}}}}")
            else:
                lines.append(f"        {machine.name}{{{{\"{machine.name}\"}}}}")
        
        lines.append("  end")
        
        # Track mould-component connections to avoid duplicates
        ebm_mould_component_connections = set()  # (mould_node_id, component_node_id)
        
        # Connections
        for machine in blowers:
            active_mould_id = active_assignments.get(machine.id)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            
            active_moulds = []
            inactive_moulds = []
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould:
                    if mould.id == active_mould_id:
                        active_moulds.append(mould)
                    else:
                        inactive_moulds.append(mould)
            
            if active_moulds:
                mould_names = " & ".join([_extract_mould_id(m) for m in active_moulds])
                lines.append(f"    {machine.name} --> {mould_names}")
                # Add mould-component connections (avoid duplicates)
                for mould in active_moulds:
                    mould_node_id = _extract_mould_id(mould)
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component:
                            node_id = _get_node_id(component=component)
                            connection_key = (mould_node_id, node_id)
                            if connection_key not in ebm_mould_component_connections:
                                ebm_mould_component_connections.add(connection_key)
                                lines.append(f"    {mould_node_id} --> {node_id}")
            
            if inactive_moulds:
                mould_names = " & ".join([_extract_mould_id(m) for m in inactive_moulds])
                lines.append(f"    {machine.name} -.-> {mould_names}")
                # Add mould-component connections (avoid duplicates)
                for mould in inactive_moulds:
                    mould_node_id = _extract_mould_id(mould)
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component:
                            node_id = _get_node_id(component=component)
                            connection_key = (mould_node_id, node_id)
                            if connection_key not in ebm_mould_component_connections:
                                ebm_mould_component_connections.add(connection_key)
                                lines.append(f"    {mould_node_id} --> {node_id}")
        
        # Connect unconnected moulds to Unknown machine
        if unconnected:
            unconnected_names = " & ".join([_extract_mould_id(m) for m in unconnected])
            lines.append(f"    BMUnknown -.-> {unconnected_names}")
            # Add mould-component connections (avoid duplicates)
            for mould in unconnected:
                mould_node_id = _extract_mould_id(mould)
                component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                for cm in component_moulds:
                    component = session.query(Component).filter_by(id=cm.component_id).first()
                    if component:
                        node_id = _get_node_id(component=component)
                        connection_key = (mould_node_id, node_id)
                        if connection_key not in ebm_mould_component_connections:
                            ebm_mould_component_connections.add(connection_key)
                            lines.append(f"    {mould_node_id} --> {node_id}")
    
    # Direct Injection subgraph
    direct_injection_machines = [m for m in injectors if m not in preform_machines]
    if direct_injection_machines:
        lines.append(" subgraph Direct_Injection[\"Direct Injection\"]")
        
        # Collect ONLY DI moulds and DPI products (exclude SM and EBM moulds)
        unique_machines = set()
        unique_moulds = {}  # mould_id -> (mould, label)
        unique_components = {}  # component_id -> (component, is_intermediate)
        
        for machine in direct_injection_machines:
            unique_machines.add(machine)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould and mould.id not in unique_moulds:
                    mould_short_id = _extract_mould_id(mould)
                    # Only include DI moulds (start with "DI" or "D" but not "EBM" or "SM")
                    if not (mould_short_id.startswith('DI') or (mould_short_id.startswith('D') and len(mould_short_id) > 1 and mould_short_id[1].isdigit())):
                        continue
                    if mould_short_id.startswith('EBM') or mould_short_id.startswith('SM'):
                        continue
                    
                    # Use simple label (just the mould name/group, not formatted)
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    unique_moulds[mould.id] = (mould, simple_label)
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component and not component.is_intermediate:
                            # Only include DPI products (start with "DPI")
                            node_id = _get_node_id(component=component)
                            if node_id.startswith('DPI'):
                                unique_components[component.id] = (component, False)
        
        # Get all DI moulds and DPI products that exist (even if not connected)
        all_di_moulds = session.query(Mould).all()
        for mould in all_di_moulds:
            mould_short_id = _extract_mould_id(mould)
            is_di_mould = (mould_short_id.startswith('DI') or 
                          (mould_short_id.startswith('D') and len(mould_short_id) > 1 and mould_short_id[1].isdigit()))
            if is_di_mould and not mould_short_id.startswith('EBM') and not mould_short_id.startswith('SM'):
                if mould.id not in unique_moulds:
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    unique_moulds[mould.id] = (mould, simple_label)
                    # Get products from this mould
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component and not component.is_intermediate:
                            node_id = _get_node_id(component=component)
                            if node_id.startswith('DPI'):
                                unique_components[component.id] = (component, False)
        
        # Get all DPI products
        all_products = session.query(Component).filter_by(is_intermediate=False).all()
        for product in all_products:
            node_id = _get_node_id(component=product)
            if node_id.startswith('DPI') and product.id not in unique_components:
                unique_components[product.id] = (product, False)
        
        # Check for unconnected DI moulds only
        all_di_moulds_filtered = [m for m in all_di_moulds 
                                  if (_extract_mould_id(m).startswith('DI') or 
                                      (_extract_mould_id(m).startswith('D') and len(_extract_mould_id(m)) > 1 and _extract_mould_id(m)[1].isdigit()))
                                      and not _extract_mould_id(m).startswith('EBM') 
                                      and not _extract_mould_id(m).startswith('SM')]
        unconnected = get_unconnected_moulds(direct_injection_machines, all_di_moulds_filtered)
        if unconnected:
            unknown_machine = type('obj', (object,), {'name': 'IMUnknown', 'id': -1})()
            unique_machines.add(unknown_machine)
            # Add unconnected DI moulds to unique_moulds if not already there
            for mould in unconnected:
                if mould.id not in unique_moulds:
                    simple_label = mould.mould_group if mould.mould_group else mould.name
                    unique_moulds[mould.id] = (mould, simple_label)
        
        # Define all nodes - machines first, then products, then moulds (like original)
        for machine in sorted(unique_machines, key=lambda m: m.name):
            if machine.name == 'IMUnknown':
                lines.append(f"        IMUnknown{{{{\"Unknown\"}}}}")
            else:
                lines.append(f"        {machine.name}{{{{\"{machine.name}\"}}}}")
        for component_id in sorted(unique_components.keys()):
            component, _ = unique_components[component_id]
            node_id = _get_node_id(component=component)
            lines.append(f"        {node_id}([\"{component.name}\"])")
        for mould_id in sorted(unique_moulds.keys()):
            mould, label = unique_moulds[mould_id]
            mould_node_id = _extract_mould_id(mould)
            lines.append(f"        {mould_node_id}[[\"{label}\"]]")
        
        lines.append("  end")
        
        # Track mould-component connections to avoid duplicates
        mould_component_connections = set()  # (mould_node_id, component_node_id)
        
        # Connections with assignment awareness
        for machine in direct_injection_machines:
            active_mould_id = active_assignments.get(machine.id)
            machine_moulds = session.query(MachineMould).filter_by(machine_id=machine.id).all()
            
            active_moulds = []
            inactive_moulds = []
            for mm in machine_moulds:
                mould = session.query(Mould).filter_by(id=mm.mould_id).first()
                if mould:
                    if mould.id == active_mould_id:
                        active_moulds.append(mould)
                    else:
                        inactive_moulds.append(mould)
            
            # Active moulds: solid lines
            if active_moulds:
                # Filter out moulds that are actually components
                real_active_moulds = [m for m in active_moulds if not session.query(Component).filter_by(name=m.name).first()]
                for mould in real_active_moulds:
                    mould_node_id = _extract_mould_id(mould)
                    lines.append(f"    {machine.name} --> {mould_node_id}")
                    # Add mould-component connections (avoid duplicates)
                    component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                    for cm in component_moulds:
                        component = session.query(Component).filter_by(id=cm.component_id).first()
                        if component and not component.is_intermediate:
                            node_id = _get_node_id(component=component)
                            connection_key = (mould_node_id, node_id)
                            if connection_key not in mould_component_connections:
                                mould_component_connections.add(connection_key)
                                lines.append(f"    {mould_node_id} --> {node_id}")
            
            # Inactive moulds: dashed lines
            if inactive_moulds:
                # Filter out moulds that are actually components
                real_inactive_moulds = [m for m in inactive_moulds if not session.query(Component).filter_by(name=m.name).first()]
                if real_inactive_moulds:
                    mould_names = " & ".join([_extract_mould_id(m) for m in real_inactive_moulds])
                    lines.append(f"    {machine.name} -.-> {mould_names}")
                    # Add mould-component connections (avoid duplicates)
                    for mould in real_inactive_moulds:
                        mould_node_id = _extract_mould_id(mould)
                        component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                        for cm in component_moulds:
                            component = session.query(Component).filter_by(id=cm.component_id).first()
                            if component and not component.is_intermediate:
                                node_id = _get_node_id(component=component)
                                connection_key = (mould_node_id, node_id)
                                if connection_key not in mould_component_connections:
                                    mould_component_connections.add(connection_key)
                                    lines.append(f"    {mould_node_id} --> {node_id}")
        
        # Connect unconnected moulds to Unknown machine
        if unconnected:
            unconnected_names = " & ".join([_extract_mould_id(m) for m in unconnected])
            lines.append(f"    IMUnknown -.-> {unconnected_names}")
            # Add mould-component connections (avoid duplicates)
            for mould in unconnected:
                mould_node_id = _extract_mould_id(mould)
                component_moulds = session.query(ComponentMould).filter_by(mould_id=mould.id).all()
                for cm in component_moulds:
                    component = session.query(Component).filter_by(id=cm.component_id).first()
                    if component and not component.is_intermediate:
                        node_id = _get_node_id(component=component)
                        connection_key = (mould_node_id, node_id)
                        if connection_key not in mould_component_connections:
                            mould_component_connections.add(connection_key)
                            lines.append(f"    {mould_node_id} --> {node_id}")
    
    # Add class assignments for all nodes (matching production_flow.txt format)
    lines.append("")
    
    # Collect all nodes from the generated lines (more reliable than re-querying)
    all_machines = set()
    all_moulds = set()
    unused_moulds = set()  # Moulds connected to Unknown machines
    all_preforms = set()
    all_products = set()
    
    # First pass: identify moulds connected to Unknown machines
    for i, line in enumerate(lines):
        # Check for connections to Unknown machines
        if ('IMUnknown' in line or 'BMUnknown' in line) and ('-.->' in line or '-->' in line):
            # Extract mould names from the connection
            if '-.->' in line:
                parts = line.split('-.->')
            else:
                parts = line.split('-->')
            if len(parts) > 1:
                mould_list = parts[1].strip()
                # Parse mould names (can be single or multiple with &)
                for mould_name in mould_list.split('&'):
                    mould_name = mould_name.strip()
                    if mould_name:
                        unused_moulds.add(mould_name)
    
    # Parse the generated lines to extract all node IDs
    for line in lines:
        # Machines: {{"name"}} or {{"name"}}
        if '{{{' in line or ('{{' in line and '}}' in line and '[' not in line and '(' not in line):
            # Extract machine ID (before the {{) not the label
            # Format: "        SBM_FLEET{{"SBM FLEET SM1-SM6"}}"
            parts = line.split('{{')
            if parts:
                machine_id = parts[0].strip()
                # Skip if it's just whitespace or subgraph declaration
                if machine_id and not machine_id.startswith('subgraph') and machine_id != 'end':
                    all_machines.add(machine_id)
        # Moulds: [["label"]]
        elif '[[' in line and ']]' in line:
            # Extract mould ID (before the [[)
            parts = line.split('[[')
            if parts:
                mould_id = parts[0].strip()
                if mould_id:
                    all_moulds.add(mould_id)
        # Preforms: [/"label"/]
        elif '/"' in line and '/]' in line:
            # Extract preform ID (before the [/")
            parts = line.split('[/"')
            if parts:
                preform_id = parts[0].strip()
                if preform_id:
                    all_preforms.add(preform_id)
        # Products: (["label"]) or (["label"])
        elif '((' in line or '([' in line:
            # Extract product ID (before the ([" or ((")
            if '((' in line:
                parts = line.split('((')
            else:
                parts = line.split('(["')
            if parts:
                product_id = parts[0].strip()
                if product_id:
                    all_products.add(product_id)
    
    # Add Unknown machines if they appear
    if any('IMUnknown' in line or 'BMUnknown' in line for line in lines):
        all_machines.add('IMUnknown')
        all_machines.add('BMUnknown')
    if any('SBM_FLEET' in line for line in lines):
        all_machines.add('SBM_FLEET')
    
    # Add class assignments
    for machine_name in sorted(all_machines):
        lines.append(f"     {machine_name}:::machine")
    
    # Assign moulds - use "unused" for those connected to Unknown machines
    for mould_name in sorted(all_moulds):
        if mould_name in unused_moulds:
            lines.append(f"     {mould_name}:::unused")
        else:
            lines.append(f"     {mould_name}:::mould")
    
    for preform_name in sorted(all_preforms):
        lines.append(f"     {preform_name}:::preform")
    
    for product_name in sorted(all_products):
        lines.append(f"     {product_name}:::product")
    
    # Add class definitions
    lines.append("    classDef machine fill:#FF914D,stroke:#333,stroke-width:2px,color:#fff")
    lines.append("    classDef mould fill:#5271FF,stroke:#000,stroke-width:1.5px,color:#fff")
    lines.append("    classDef product fill:#00BF63,stroke:#1B5E20,stroke-width:2px,color:#fff")
    lines.append("    classDef preform fill:#FFDE59,stroke:#B8860B,stroke-width:1px,color:#000")
    lines.append("    classDef unused fill:#f5f5f5,stroke:#9e9e9e,stroke-dasharray: 5 5,color:#9e9e9e")
    
    return "\n".join(lines)


def _format_mould_label(mould: Mould, session: Session) -> str:
    """Format mould label for Mermaid graph."""
    parts = []
    
    # Group name or mould name
    if mould.mould_group:
        parts.append(mould.mould_group)
    else:
        parts.append(mould.name)
    
    # Copy number
    if mould.copy_number and mould.mould_group:
        # Count total copies in group
        total_copies = session.query(Mould).filter_by(mould_group=mould.mould_group).count()
        parts.append(f"mould {mould.copy_number}/{total_copies}")
    
    # Runner type
    if mould.runner_type:
        runner_str = "Hot Runner" if mould.runner_type == RunnerType.HOT_RUNNER else "Cold Runner"
        parts.append(runner_str)
    
    # Cycle time - get from machine that uses this mould
    machine_mould = session.query(MachineMould).filter_by(mould_id=mould.id).first()
    if machine_mould:
        machine = session.query(Machine).filter_by(id=machine_mould.machine_id).first()
        if machine and machine.cycle_time_seconds:
            parts.append(f"cycle time {machine.cycle_time_seconds}s")
            # Efficiency placeholder (would need actual calculation)
            parts.append("(100% eff)")
    
    return " | ".join(parts)
