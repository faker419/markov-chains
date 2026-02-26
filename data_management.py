"""
Data management CRUD functions for Streamlit interface.
"""
import streamlit as st
import pandas as pd
from sqlalchemy.orm import Session
from models import (
    Component, Mould, Machine, ComponentMould, MachineMould, ComponentProcess,
    MouldInventory, MouldAssignment, ProcessType, MachineType, RunnerType
)
import json


# Products management removed - Components are now the final products


def show_components_management(session: Session):
    """CRUD interface for Components."""
    st.header("🔧 Components Management")
    st.markdown("Manage components and link them to moulds that create them.")
    
    # Display existing components
    components = session.query(Component).all()
    
    if components:
        st.subheader("Existing Components")
        component_data = []
        for c in components:
            moulds = session.query(Mould).join(ComponentMould).filter(
                ComponentMould.component_id == c.id
            ).all()
            mould_names = ", ".join([m.name for m in moulds]) if moulds else "None"
            component_data.append({
                'ID': c.id,
                'Name': c.name,
                'Demand': f"{c.demand:,.0f}" if c.demand else 'Not set',
                'Is WIP': 'Yes' if c.is_intermediate else 'No',
                'Initial Stock': f"{c.initial_stock:,.0f}" if c.is_intermediate else 'N/A',
                'Moulds': mould_names
            })
        df = pd.DataFrame(component_data)
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("ℹ️ No components found. Add components manually below, or they will be created when you set up process flows.")
    
    # Add/Edit form — key suffix so changing selection reloads all fields
    with st.expander("➕ Add New Component / ✏️ Edit Component"):
        edit_id = st.selectbox(
            "Edit existing component (or leave as 'New')",
            options=['New'] + [f"{c.id}: {c.name}" for c in components],
            key="component_edit_select"
        )
        
        if edit_id != 'New':
            component_id_sel = int(edit_id.split(':')[0])
            component = session.query(Component).filter_by(id=component_id_sel).first()
        else:
            component_id_sel = "new"
            component = None
        
        _k = f"_c{component_id_sel}"
        name = st.text_input("Component Name", value=component.name if component else "", key=f"component_name{_k}")
        
        demand = st.number_input(
            "Quantity to Produce",
            min_value=0.0,
            value=float(component.demand) if component and component.demand is not None else 0.0,
            step=1000.0,
            format="%.0f",
            help="Total quantity to produce for this component (time period is controlled by Simulation Days)",
            key=f"component_demand{_k}"
        )
        
        col1, col2 = st.columns(2)
        with col1:
            is_intermediate = st.checkbox(
                "Is Intermediate Component (WIP Buffer)",
                value=bool(component.is_intermediate) if component else False,
                help="Check if this component is stored in WIP buffer (e.g., preforms)",
                key=f"component_intermediate{_k}"
            )
        with col2:
            if is_intermediate:
                initial_stock = st.number_input(
                    "Initial Stock (Day 0)",
                    min_value=0.0,
                    value=float(component.initial_stock) if component and component.initial_stock is not None else 0.0,
                    step=100.0,
                    format="%.0f",
                    help="Starting WIP buffer level at beginning of simulation",
                    key=f"component_initial_stock{_k}"
                )
            else:
                initial_stock = 0.0
        
        st.subheader("Moulds that create this component")
        all_moulds = session.query(Mould).all()
        if all_moulds:
            if component:
                current_mould_ids = [cm.mould_id for cm in session.query(ComponentMould).filter_by(component_id=component.id).all()]
            else:
                current_mould_ids = []
            
            def format_mould_option(mid):
                m = session.query(Mould).filter_by(id=mid).first()
                if not m:
                    return "Unknown"
                compat = session.query(Machine).join(MachineMould).filter(MachineMould.mould_id == mid).all()
                return f"{m.name} ({', '.join(x.name for x in compat) or 'No machines'})"
            
            selected_mould_ids = st.multiselect(
                "Select moulds",
                options=[m.id for m in all_moulds],
                default=current_mould_ids,
                format_func=format_mould_option,
                key=f"component_moulds{_k}"
            )
        else:
            st.info("No moulds available. Create moulds first.")
            selected_mould_ids = []
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("💾 Save Component", type="primary", use_container_width=True, key=f"save_component{_k}"):
                try:
                    if component:
                        component.name = name
                        component.demand = demand
                        component.is_intermediate = is_intermediate
                        component.initial_stock = initial_stock if is_intermediate else 0.0
                        # Update mould associations
                        session.query(ComponentMould).filter_by(component_id=component.id).delete()
                        for mould_id in selected_mould_ids:
                            session.add(ComponentMould(component_id=component.id, mould_id=mould_id))
                        st.success(f"Component '{name}' updated!")
                    else:
                        new_component = Component(
                            name=name,
                            demand=demand,
                            is_intermediate=is_intermediate,
                            initial_stock=initial_stock if is_intermediate else 0.0
                        )
                        session.add(new_component)
                        session.flush()
                        for mould_id in selected_mould_ids:
                            session.add(ComponentMould(component_id=new_component.id, mould_id=mould_id))
                        st.success(f"Component '{name}' created!")
                    session.commit()
                    st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()
        
        with col2:
            if component and st.button("🗑️ Delete Component", use_container_width=True, key=f"del_component{_k}"):
                try:
                    # Check if component has process flow
                    process = session.query(ComponentProcess).filter_by(component_id=component.id).first()
                    if process:
                        st.warning(f"Cannot delete: Component has a process flow defined. Delete process flow first.")
                    else:
                        session.query(ComponentMould).filter_by(component_id=component.id).delete()
                        session.delete(component)
                        session.commit()
                        st.success(f"Component '{component.name}' deleted!")
                        st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()


def show_machines_management(session: Session):
    """CRUD interface for Machines."""
    st.header("⚙️ Machines Management")
    st.markdown("Manage machines and their specifications.")
    
    # Display existing machines
    try:
        machines = session.query(Machine).all()
        machine_count = len(machines)
        
        # Debug info (can be removed later)
        if machine_count == 0:
            # Try a direct count query
            count = session.query(Machine).count()
            if count > 0:
                st.warning(f"⚠️ Found {count} machines in database but query returned empty. This may be a session issue.")
                # Try refreshing
                session.expire_all()
                machines = session.query(Machine).all()
    except Exception as e:
        st.error(f"Error querying machines: {e}")
        import traceback
        st.code(traceback.format_exc())
        machines = []
    
    if machines:
        st.subheader("Existing Machines")
        machine_data = []
        for m in machines:
            compatible_moulds = session.query(Mould).join(MachineMould).filter(
                MachineMould.machine_id == m.id
            ).all()
            mould_names = ", ".join([mo.name for mo in compatible_moulds]) if compatible_moulds else "None"
            machine_data.append({
                'ID': m.id,
                'Name': m.name,
                'Type': m.machine_type.value,
                'Cycle Time (sec)': f"{m.cycle_time_seconds:.1f}" if m.cycle_time_seconds else "N/A",
                'Electronic Wait (min)': f"{m.electronic_wait_minutes:.1f}",
                'Requires Heating': 'Yes' if m.requires_heating else 'No',
                'Preheat Target (°C)': f"{m.preheat_target_temp:.1f}" if m.requires_heating else "N/A",
                'Heat Rate (°C/min)': f"{m.heat_rate:.3f}" if m.heat_rate > 0 else "N/A",
                'Decay Rate (°C/min)': f"{m.decay_rate:.3f}" if m.decay_rate > 0 else "N/A",
                'Compatible Moulds': mould_names
            })
        df = pd.DataFrame(machine_data)
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("ℹ️ No machines found. Click 'Create Initial Data' in the sidebar to populate from production_flow.txt, or add machines manually below.")
    
    # Add/Edit form — key suffix so changing selection reloads all fields
    with st.expander("➕ Add New Machine / ✏️ Edit Machine"):
        edit_id = st.selectbox(
            "Edit existing machine (or leave as 'New')",
            options=['New'] + [f"{m.id}: {m.name}" for m in machines],
            key="machine_edit_select"
        )
        
        if edit_id != 'New':
            machine_id_sel = int(edit_id.split(':')[0])
            machine = session.query(Machine).filter_by(id=machine_id_sel).first()
        else:
            machine_id_sel = "new"
            machine = None
        
        _k = f"_m{machine_id_sel}"
        mt_options = [mt.value for mt in MachineType]
        mt_index = 0
        if machine and machine.machine_type:
            try:
                mt_index = mt_options.index(machine.machine_type.value)
            except ValueError:
                mt_index = 0
        
        col1, col2 = st.columns(2)
        with col1:
            name = st.text_input("Machine Name", value=machine.name if machine else "", key=f"machine_name{_k}")
        with col2:
            machine_type = st.selectbox(
                "Machine Type",
                options=mt_options,
                index=mt_index,
                key=f"machine_type{_k}"
            )
        
        cycle_time = st.number_input(
            "Cycle Time (seconds)",
            min_value=1.0,
            value=float(machine.cycle_time_seconds) if machine and machine.cycle_time_seconds is not None else 18.0,
            step=0.5,
            format="%.1f",
            help="Time per cycle in seconds. Production = (600/cycle_time) × mould_cavitation per 10-minute step.",
            key=f"machine_cycle_time{_k}"
        )
        
        st.subheader("Electronic & Thermal Parameters")
        requires_heating = st.checkbox(
            "Requires heating (preheat after power loss)",
            value=bool(machine.requires_heating) if machine else False,
            help="If set, machine must reach preheat_target_temp before running (e.g. hot-runner preform injectors).",
            key=f"machine_requires_heating{_k}"
        )
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            electronic_wait = st.number_input(
                "Electronic Wait (minutes)",
                min_value=0.0,
                value=float(machine.electronic_wait_minutes) if machine is not None and machine.electronic_wait_minutes is not None else 40.0,
                step=5.0,
                format="%.1f",
                help="Electronic reboot time (0 for BM/SBM, ~40 for injectors)",
                key=f"machine_electronic_wait{_k}"
            )
        with col2:
            preheat_target = st.number_input(
                "Preheat Target (°C)",
                min_value=0.0,
                value=float(machine.preheat_target_temp) if machine and machine.preheat_target_temp is not None else 0.0,
                step=10.0,
                format="%.1f",
                help="Target operating temperature. 0 = no warm-up needed. IM1/IM10 use ~220°C.",
                key=f"machine_preheat_target{_k}"
            )
        with col3:
            heat_rate = st.number_input(
                "Heat Rate (°C/min)",
                min_value=0.0,
                value=float(machine.heat_rate) if machine and machine.heat_rate is not None else 0.0,
                step=0.1,
                format="%.3f",
                help="°C gained per minute while heating.",
                key=f"machine_heat_rate{_k}"
            )
        with col4:
            decay_rate = st.number_input(
                "Decay Rate (°C/min)",
                min_value=0.0,
                value=float(machine.decay_rate) if machine and machine.decay_rate is not None else 0.0,
                step=0.01,
                format="%.3f",
                help="°C lost per minute when powered off.",
                key=f"machine_decay_rate{_k}"
            )
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("💾 Save Machine", type="primary", use_container_width=True, key=f"save_machine{_k}"):
                try:
                    if machine:
                        machine.name = name
                        machine.machine_type = MachineType(machine_type)
                        machine.cycle_time_seconds = cycle_time
                        machine.electronic_wait_minutes = electronic_wait
                        machine.requires_heating = requires_heating
                        machine.preheat_target_temp = preheat_target
                        machine.heat_rate = heat_rate
                        machine.decay_rate = decay_rate
                        st.success(f"Machine '{name}' updated!")
                    else:
                        new_machine = Machine(
                            name=name,
                            machine_type=MachineType(machine_type),
                            cycle_time_seconds=cycle_time,
                            electronic_wait_minutes=electronic_wait,
                            requires_heating=requires_heating,
                            preheat_target_temp=preheat_target,
                            heat_rate=heat_rate,
                            decay_rate=decay_rate
                        )
                        session.add(new_machine)
                        st.success(f"Machine '{name}' created!")
                    session.commit()
                    st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()
        
        with col2:
            if machine and st.button("🗑️ Delete Machine", use_container_width=True, key=f"del_machine{_k}"):
                try:
                    # Check if machine has mould associations
                    mould_count = session.query(MachineMould).filter_by(machine_id=machine.id).count()
                    if mould_count > 0:
                        st.warning(f"Cannot delete: Machine has {mould_count} mould association(s). Remove associations first.")
                    else:
                        session.delete(machine)
                        session.commit()
                        st.success(f"Machine '{machine.name}' deleted!")
                        st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()


def show_moulds_management(session: Session):
    """CRUD interface for Moulds."""
    st.header("🔩 Moulds Management")
    st.markdown("Manage moulds and their compatibility with machines.")
    st.caption("💡 **Runner Type**: 🔥 Hot Runner = no material waste, faster cycles | ❄️ Cold Runner = material waste, gate removal time")
    
    # Display existing moulds
    try:
        moulds = session.query(Mould).all()
        mould_count = len(moulds)
        
        # Debug info (can be removed later)
        if mould_count == 0:
            # Try a direct count query
            count = session.query(Mould).count()
            if count > 0:
                st.warning(f"⚠️ Found {count} moulds in database but query returned empty. This may be a session issue.")
                # Try refreshing
                session.expire_all()
                moulds = session.query(Mould).all()
    except Exception as e:
        st.error(f"Error querying moulds: {e}")
        import traceback
        st.code(traceback.format_exc())
        moulds = []
    
    if moulds:
        st.subheader("Existing Moulds")
        mould_data = []
        for m in moulds:
            components = session.query(Component).join(ComponentMould).filter(
                ComponentMould.mould_id == m.id
            ).all()
            component_names = ", ".join([c.name for c in components]) if components else "None"
            # Get compatible machines (explicit MachineMould relationships)
            compatible_machines = session.query(Machine).join(MachineMould).filter(
                MachineMould.mould_id == m.id
            ).all()
            machine_names = ", ".join([ma.name for ma in compatible_machines]) if compatible_machines else "None"
            
            # Get inventory information
            inventory = session.query(MouldInventory).filter_by(mould_id=m.id).first()
            inventory_str = f"{inventory.quantity_available} available" if inventory else "Not set"
            if inventory and inventory.quantity_damaged > 0:
                inventory_str += f", {inventory.quantity_damaged} damaged"
            
            # Format runner type with emoji for better visibility
            if m.runner_type:
                runner_type_str = "🔥 Hot Runner" if m.runner_type == RunnerType.HOT_RUNNER else "❄️ Cold Runner"
            else:
                runner_type_str = "—"
            
            # Show is_hot_runner status (for simulation)
            hot_runner_flag = "✓" if m.is_hot_runner else "—"
            
            # Format mould group and copy number
            if m.mould_group:
                if m.copy_number:
                    group_display = f"{m.mould_group} (Copy {m.copy_number})"
                else:
                    group_display = m.mould_group
            else:
                group_display = "—"
            
            mould_data.append({
                'ID': m.id,
                'Name': m.name,
                'Group': group_display,
                'Cavitation': m.cavitation,
                'Runner Type': runner_type_str,
                'Hot Runner (Sim)': hot_runner_flag,
                'Inventory': inventory_str,
                'Compatible Machines': machine_names,
                'Components': component_names
            })
        df = pd.DataFrame(mould_data)
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("ℹ️ No moulds found. Click 'Create Initial Data' in the sidebar to populate from production_flow.txt, or add moulds manually below.")
    
    # Add/Edit form — key suffix so changing selection reloads all fields
    machines_for_mould = session.query(Machine).all()
    with st.expander("➕ Add New Mould / ✏️ Edit Mould"):
        edit_id = st.selectbox(
            "Edit existing mould (or leave as 'New')",
            options=['New'] + [f"{m.id}: {m.name}" for m in moulds],
            key="mould_edit_select"
        )
        
        if edit_id != 'New':
            mould_id_sel = int(edit_id.split(':')[0])
            mould = session.query(Mould).filter_by(id=mould_id_sel).first()
        else:
            mould_id_sel = "new"
            mould = None
        
        _k = f"_mo{mould_id_sel}"
        
        name = st.text_input("Mould Name", value=mould.name if mould else "", key=f"mould_name{_k}")
        
        st.subheader("📦 Mould Group (for Sets)")
        st.caption("Moulds with the same group are copies of the same design. Leave group empty for single moulds.")
        col_group1, col_group2 = st.columns(2)
        with col_group1:
            mould_group_input = st.text_input(
                "Mould Group Name",
                value=mould.mould_group if mould and mould.mould_group else "",
                help="Group name for mould sets (e.g. 'Spout Red Cover'). Leave empty if not part of a set.",
                key=f"mould_group{_k}"
            )
        with col_group2:
            copy_number_input = st.number_input(
                "Copy Number (within set)",
                min_value=0,
                value=int(mould.copy_number) if mould and mould.copy_number is not None else 0,
                help="1, 2, 3 for 'mould 1/3'. Use 0 if not part of a set.",
                key=f"mould_copy_number{_k}"
            )
        
        col1, col2, col3 = st.columns(3)
        with col1:
            cavitation = st.number_input(
                "Cavitation (parallel cavities)",
                min_value=1,
                value=mould.cavitation if mould else 1,
                step=1,
                help="Number of parts produced per cycle",
                key=f"mould_cavitation{_k}"
            )
        with col2:
            rt_options = [None, RunnerType.HOT_RUNNER, RunnerType.COLD_RUNNER]
            rt_index = 0
            if mould and mould.runner_type:
                rt_index = 1 if mould.runner_type == RunnerType.HOT_RUNNER else 2
            runner_type = st.selectbox(
                "🔥 Runner Type",
                options=rt_options,
                index=rt_index,
                format_func=lambda x: "Not specified" if x is None else ("🔥 Hot Runner" if x == RunnerType.HOT_RUNNER else "❄️ Cold Runner"),
                help="Hot Runner: no material waste, faster. Cold Runner: material waste, gate removal.",
                key=f"mould_runner_type{_k}"
            )
            is_hot_runner = (runner_type == RunnerType.HOT_RUNNER) if runner_type else (bool(mould.is_hot_runner) if mould else False)
        with col3:
            if runner_type == RunnerType.HOT_RUNNER:
                st.info("🔥 **Hot Runner**: No waste, faster cycles")
            elif runner_type == RunnerType.COLD_RUNNER:
                st.info("❄️ **Cold Runner**: Material waste, gate removal")
            else:
                st.caption("Select runner type")
        
        st.subheader("📦 Physical Inventory")
        st.caption("How many physical copies of this mould type exist in the factory.")
        existing_inventory = session.query(MouldInventory).filter_by(mould_id=mould.id).first() if mould else None
        col1, col2 = st.columns(2)
        with col1:
            quantity_available = st.number_input(
                "Quantity Available",
                min_value=0,
                value=existing_inventory.quantity_available if existing_inventory else 1,
                step=1,
                help="How many of this mould type are available and working",
                key=f"mould_inventory_available{_k}"
            )
        with col2:
            quantity_damaged = st.number_input(
                "Quantity Damaged",
                min_value=0,
                value=existing_inventory.quantity_damaged if existing_inventory else 0,
                step=1,
                help="How many of this mould type are currently damaged",
                key=f"mould_inventory_damaged{_k}"
            )
        
        st.subheader("Compatible Machines")
        st.caption("Select which machines can run this mould.")
        if mould:
            current_machine_ids = [mm.machine_id for mm in session.query(MachineMould).filter_by(mould_id=mould.id).all()]
        else:
            current_machine_ids = []
        machine_options = [m.id for m in machines_for_mould]
        if not machine_options:
            st.warning("No machines in database. Create machines first to link compatibility.")
        selected_machine_ids = st.multiselect(
            "Select compatible machines",
            options=machine_options,
            default=[x for x in current_machine_ids if x in machine_options],
            format_func=lambda x: session.query(Machine).filter_by(id=x).first().name if session.query(Machine).filter_by(id=x).first() else str(x),
            help="Machines that can run this mould",
            key=f"mould_machines{_k}"
        )
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("💾 Save Mould", type="primary", use_container_width=True, key=f"save_mould{_k}"):
                try:
                    if mould:
                        mould.name = name
                        mould.cavitation = cavitation
                        mould.runner_type = runner_type
                        mould.is_hot_runner = is_hot_runner
                        mould.mould_group = (mould_group_input or "").strip() or None
                        mould.copy_number = copy_number_input if ((mould_group_input or "").strip() and copy_number_input) else None
                        # Update machine associations
                        session.query(MachineMould).filter_by(mould_id=mould.id).delete()
                        for machine_id in selected_machine_ids:
                            session.add(MachineMould(machine_id=machine_id, mould_id=mould.id))
                        
                        # Update or create inventory entry
                        inventory = session.query(MouldInventory).filter_by(mould_id=mould.id).first()
                        if inventory:
                            inventory.quantity_available = quantity_available
                            inventory.quantity_damaged = quantity_damaged
                        else:
                            inventory = MouldInventory(
                                mould_id=mould.id,
                                quantity_available=quantity_available,
                                quantity_damaged=quantity_damaged
                            )
                            session.add(inventory)
                        
                        st.success(f"Mould '{name}' updated!")
                    else:
                        new_mould = Mould(
                            name=name,
                            cavitation=cavitation,
                            runner_type=runner_type,
                            is_hot_runner=is_hot_runner,
                            mould_group=(mould_group_input or "").strip() or None,
                            copy_number=copy_number_input if ((mould_group_input or "").strip() and copy_number_input) else None
                        )
                        session.add(new_mould)
                        session.flush()
                        for machine_id in selected_machine_ids:
                            session.add(MachineMould(machine_id=machine_id, mould_id=new_mould.id))
                        
                        # Create inventory entry for new mould
                        inventory = MouldInventory(
                            mould_id=new_mould.id,
                            quantity_available=quantity_available,
                            quantity_damaged=quantity_damaged
                        )
                        session.add(inventory)
                        
                        st.success(f"Mould '{name}' created!")
                    session.commit()
                    st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()
        
        with col2:
            if mould and st.button("🗑️ Delete Mould", use_container_width=True, key=f"del_mould{_k}"):
                try:
                    # Check if mould is used in components
                    component_count = session.query(ComponentMould).filter_by(mould_id=mould.id).count()
                    if component_count > 0:
                        st.warning(f"Cannot delete: Mould is used by {component_count} component(s). Remove associations first.")
                    else:
                        # Delete machine associations
                        session.query(MachineMould).filter_by(mould_id=mould.id).delete()
                        session.delete(mould)
                        session.commit()
                        st.success(f"Mould '{mould.name}' deleted!")
                        st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()


def show_component_process_management(session: Session):
    """CRUD interface for Component Process Flows."""
    st.header("🔄 Component Process Flows")
    st.markdown("Define how each component is produced (process flow).")
    
    # Display existing process flows
    processes = session.query(ComponentProcess).all()
    components = session.query(Component).all()
    
    if processes:
        st.subheader("Existing Process Flows")
        process_data = []
        for p in processes:
            component = session.query(Component).filter_by(id=p.component_id).first()
            injection_mould = session.query(Mould).filter_by(id=p.injection_mould_id).first() if p.injection_mould_id else None
            stretch_mould = session.query(Mould).filter_by(id=p.stretch_mould_id).first() if p.stretch_mould_id else None
            blow_mould = session.query(Mould).filter_by(id=p.blow_mould_id).first() if p.blow_mould_id else None
            
            # Parse allowed preform IDs
            preform_names = []
            if p.allowed_preform_ids:
                try:
                    preform_ids = json.loads(p.allowed_preform_ids)
                    for pid in preform_ids:
                        preform = session.query(Component).filter_by(id=pid).first()
                        if preform:
                            preform_names.append(preform.name)
                except:
                    pass
            
            process_data.append({
                'ID': p.id,
                'Component': component.name if component else 'N/A',
                'Process Type': p.process_type.value,
                'Injection Mould': injection_mould.name if injection_mould else 'N/A',
                'Stretch Mould': stretch_mould.name if stretch_mould else 'N/A',
                'Blow Mould': blow_mould.name if blow_mould else 'N/A',
                'Allowed Preforms': ', '.join(preform_names) if preform_names else 'N/A'
            })
        df = pd.DataFrame(process_data)
        st.dataframe(df, use_container_width=True, hide_index=True)
    
    # Add/Edit form — key suffix so changing selection reloads all fields
    with st.expander("➕ Add New Process Flow / ✏️ Edit Process Flow"):
        edit_id = st.selectbox(
            "Edit existing process flow (or leave as 'New')",
            options=['New'] + [f"{p.id}: {session.query(Component).filter_by(id=p.component_id).first().name}" for p in processes],
            key="process_edit_select"
        )
        
        if edit_id != 'New':
            process_id_sel = int(edit_id.split(':')[0])
            process = session.query(ComponentProcess).filter_by(id=process_id_sel).first()
        else:
            process_id_sel = "new"
            process = None
        
        _k = f"_p{process_id_sel}"
        final_components = [c for c in components if not c.is_intermediate]
        if not final_components:
            st.warning("No final components available. Create components (not marked as intermediate) first.")
            return
        fc_ids = [c.id for c in final_components]
        comp_index = fc_ids.index(process.component_id) if process and process.component_id in fc_ids else 0
        component_id = st.selectbox(
            "Component",
            options=fc_ids,
            index=comp_index,
            format_func=lambda x: session.query(Component).filter_by(id=x).first().name,
            help="Select the final component (not a preform)",
            key=f"process_component{_k}"
        )
        
        pt_options = [pt.value for pt in ProcessType]
        pt_index = pt_options.index(process.process_type.value) if process and process.process_type else 0
        process_type = st.selectbox(
            "Process Type",
            options=pt_options,
            index=pt_index,
            help="How this component is produced",
            key=f"process_type{_k}"
        )
        
        process_type_enum = ProcessType(process_type)
        all_moulds = session.query(Mould).all()
        
        # Show fields based on process type
        injection_mould_id = None
        stretch_mould_id = None
        blow_mould_id = None
        allowed_preform_ids = []
        
        if process_type_enum == ProcessType.DIRECT_BLOW:
            blow_mould_id = st.selectbox(
                "Blow Mould",
                options=[None] + [m.id for m in all_moulds],
                index=[None] + [m.id for m in all_moulds].index(process.blow_mould_id) + 1 if process and process.blow_mould_id else 0,
                format_func=lambda x: "Select..." if x is None else session.query(Mould).filter_by(id=x).first().name,
                key="process_blow_mould"
            )
        elif process_type_enum == ProcessType.DIRECT_INJECTION:
            injection_mould_id = st.selectbox(
                "Injection Mould",
                options=[None] + [m.id for m in all_moulds],
                index=[None] + [m.id for m in all_moulds].index(process.injection_mould_id) + 1 if process and process.injection_mould_id else 0,
                format_func=lambda x: "Select..." if x is None else session.query(Mould).filter_by(id=x).first().name,
                key="process_injection_mould"
            )
        elif process_type_enum == ProcessType.INJECTION_STRETCH:
            col1, col2 = st.columns(2)
            with col1:
                injection_mould_id = st.selectbox(
                    "Injection Mould (for preform)",
                    options=[None] + [m.id for m in all_moulds],
                    index=[None] + [m.id for m in all_moulds].index(process.injection_mould_id) + 1 if process and process.injection_mould_id else 0,
                    format_func=lambda x: "Select..." if x is None else session.query(Mould).filter_by(id=x).first().name,
                    key="process_injection_mould"
                )
            with col2:
                stretch_mould_id = st.selectbox(
                    "Stretch Mould (for final component)",
                    options=[None] + [m.id for m in all_moulds],
                    index=[None] + [m.id for m in all_moulds].index(process.stretch_mould_id) + 1 if process and process.stretch_mould_id else 0,
                    format_func=lambda x: "Select..." if x is None else session.query(Mould).filter_by(id=x).first().name,
                    key="process_stretch_mould"
                )
            
            # Preform selection (intermediate components)
            preform_components = [c for c in components if c.is_intermediate]
            if preform_components:
                current_preform_ids = []
                if process and process.allowed_preform_ids:
                    try:
                        current_preform_ids = json.loads(process.allowed_preform_ids)
                    except:
                        pass
                
                selected_preform_ids = st.multiselect(
                    "Allowed Preform Components",
                    options=[c.id for c in preform_components],
                    default=[pid for pid in current_preform_ids if pid in [c.id for c in preform_components]],
                    format_func=lambda x: session.query(Component).filter_by(id=x).first().name,
                    help="Select which preform components can be used (e.g., Preform X or Preform Y)",
                    key="process_preforms"
                )
                allowed_preform_ids = selected_preform_ids
            else:
                st.info("No preform components available. Create intermediate components first.")
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("💾 Save Process Flow", type="primary", use_container_width=True):
                try:
                    # Validate required fields
                    if process_type_enum == ProcessType.DIRECT_BLOW and not blow_mould_id:
                        st.error("Blow Mould is required for DIRECT_BLOW process")
                    elif process_type_enum == ProcessType.DIRECT_INJECTION and not injection_mould_id:
                        st.error("Injection Mould is required for DIRECT_INJECTION process")
                    elif process_type_enum == ProcessType.INJECTION_STRETCH:
                        if not injection_mould_id:
                            st.error("Injection Mould is required for INJECTION_STRETCH process")
                        elif not stretch_mould_id:
                            st.error("Stretch Mould is required for INJECTION_STRETCH process")
                        elif not allowed_preform_ids:
                            st.error("At least one preform component must be selected for INJECTION_STRETCH process")
                    else:
                        if process:
                            process.component_id = component_id
                            process.process_type = process_type_enum
                            process.injection_mould_id = injection_mould_id
                            process.stretch_mould_id = stretch_mould_id
                            process.blow_mould_id = blow_mould_id
                            process.allowed_preform_ids = json.dumps(allowed_preform_ids) if allowed_preform_ids else None
                            st.success("Process flow updated!")
                        else:
                            # Check if component already has a process flow
                            existing = session.query(ComponentProcess).filter_by(component_id=component_id).first()
                            if existing:
                                st.error(f"Component already has a process flow. Edit the existing one instead.")
                            else:
                                new_process = ComponentProcess(
                                    component_id=component_id,
                                    process_type=process_type_enum,
                                    injection_mould_id=injection_mould_id,
                                    stretch_mould_id=stretch_mould_id,
                                    blow_mould_id=blow_mould_id,
                                    allowed_preform_ids=json.dumps(allowed_preform_ids) if allowed_preform_ids else None
                                )
                                session.add(new_process)
                                st.success("Process flow created!")
                        session.commit()
                        st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    import traceback
                    st.code(traceback.format_exc())
                    session.rollback()
        
        with col2:
            if process and st.button("🗑️ Delete Process Flow", use_container_width=True):
                try:
                    session.delete(process)
                    session.commit()
                    st.success("Process flow deleted!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()


def show_mould_inventory_management(session: Session):
    """CRUD interface for Mould Inventory."""
    st.header("📦 Mould Inventory")
    st.markdown("Track how many of each mould type exist in inventory.")
    
    # Display existing inventory
    inventory_items = session.query(MouldInventory).all()
    moulds = session.query(Mould).all()
    
    if inventory_items:
        st.subheader("Existing Mould Inventory")
        inventory_data = []
        for inv in inventory_items:
            mould = session.query(Mould).filter_by(id=inv.mould_id).first()
            inventory_data.append({
                'ID': inv.id,
                'Mould': mould.name if mould else 'N/A',
                'Total Quantity': inv.quantity_available + inv.quantity_damaged,
                'Available': inv.quantity_available,
                'Damaged': inv.quantity_damaged,
                'Available %': f"{(inv.quantity_available / (inv.quantity_available + inv.quantity_damaged) * 100):.1f}%" if (inv.quantity_available + inv.quantity_damaged) > 0 else "N/A"
            })
        df = pd.DataFrame(inventory_data)
        st.dataframe(df, use_container_width=True, hide_index=True)
    
    # Add/Edit form
    with st.expander("➕ Add New Inventory Entry / ✏️ Edit Inventory Entry"):
        edit_id = st.selectbox(
            "Edit existing inventory entry (or leave as 'New')",
            options=['New'] + [f"{inv.id}: {session.query(Mould).filter_by(id=inv.mould_id).first().name}" for inv in inventory_items],
            key="inventory_edit_select"
        )
        
        if edit_id != 'New':
            inv_id = int(edit_id.split(':')[0])
            inv = session.query(MouldInventory).filter_by(id=inv_id).first()
        else:
            inv = None
        
        if not moulds:
            st.warning("No moulds available. Create moulds first.")
            return
        
        mould_id = st.selectbox(
            "Mould",
            options=[m.id for m in moulds],
            index=[m.id for m in moulds].index(inv.mould_id) if inv and inv.mould_id in [m.id for m in moulds] else 0,
            format_func=lambda x: session.query(Mould).filter_by(id=x).first().name,
            key="inventory_mould"
        )
        
        col1, col2 = st.columns(2)
        with col1:
            quantity_available = st.number_input(
                "Quantity Available",
                min_value=0,
                value=inv.quantity_available if inv else 1,
                step=1,
                help="How many of this mould type are available and working",
                key="inventory_available"
            )
        with col2:
            quantity_damaged = st.number_input(
                "Quantity Damaged",
                min_value=0,
                value=inv.quantity_damaged if inv else 0,
                step=1,
                help="How many of this mould type are currently damaged",
                key="inventory_damaged"
            )
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("💾 Save Inventory Entry", type="primary", use_container_width=True):
                try:
                    # Check if mould already has inventory entry
                    existing = session.query(MouldInventory).filter_by(mould_id=mould_id).first()
                    if existing and (not inv or existing.id != inv.id):
                        st.error(f"This mould already has an inventory entry. Edit the existing one instead.")
                    else:
                        if inv:
                            inv.mould_id = mould_id
                            inv.quantity_available = quantity_available
                            inv.quantity_damaged = quantity_damaged
                            st.success("Inventory entry updated!")
                        else:
                            new_inv = MouldInventory(
                                mould_id=mould_id,
                                quantity_available=quantity_available,
                                quantity_damaged=quantity_damaged
                            )
                            session.add(new_inv)
                            st.success("Inventory entry created!")
                        session.commit()
                        st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()
        
        with col2:
            if inv and st.button("🗑️ Delete Inventory Entry", use_container_width=True):
                try:
                    session.delete(inv)
                    session.commit()
                    st.success("Inventory entry deleted!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Error: {e}")
                    session.rollback()


# BOM management removed - replaced by ComponentProcess
