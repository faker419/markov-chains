"""
Streamlit web interface for Stochastic Capacity Simulator.
"""
import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy.orm import Session
from database import create_database_engine, get_session, init_database, create_initial_data, migrate_enum_values
from models import SimulationConfig, Machine, Component, ComponentProcess, MouldInventory, MouldAssignment, Mould, MachineMould
from monte_carlo import MonteCarloRunner
from data_management import (
    show_components_management, show_machines_management, show_moulds_management,
    show_component_process_management, show_mould_inventory_management
)
from export_mermaid import export_to_mermaid
from export_json import export_to_json_string
from seed_from_mermaid import seed_database
import json
import sys
import os
import tempfile

# Page configuration
st.set_page_config(
    page_title="Stochastic Capacity Simulator",
    page_icon="🏭",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS
st.markdown("""
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: #1f77b4;
        text-align: center;
        margin-bottom: 2rem;
    }
    .metric-card {
        background-color: #f0f2f6;
        padding: 1rem;
        border-radius: 0.5rem;
        margin: 0.5rem 0;
    }
    .recommendation-high {
        border-left: 4px solid #ff4444;
        padding-left: 1rem;
        margin: 1rem 0;
    }
    .recommendation-medium {
        border-left: 4px solid #ffaa00;
        padding-left: 1rem;
        margin: 1rem 0;
    }
    .recommendation-low {
        border-left: 4px solid #44aa44;
        padding-left: 1rem;
        margin: 1rem 0;
    }
</style>
""", unsafe_allow_html=True)

# Initialize session state
if 'simulation_results' not in st.session_state:
    st.session_state.simulation_results = None
if 'analysis' not in st.session_state:
    st.session_state.analysis = None


@st.cache_resource
def get_db_engine(database_url):
    """Get database engine with caching."""
    try:
        return create_database_engine(database_url)
    except Exception as e:
        st.error(f"Database connection error: {e}")
        return None


def main():
    st.markdown('<div class="main-header">🏭 Stochastic Capacity Simulator</div>', unsafe_allow_html=True)
    st.markdown("---")
    
    # Get database engine
    database_url = None
    engine = None
    
    # Sidebar for configuration
    with st.sidebar:
        st.header("⚙️ Configuration")
        
        # Database settings
        st.subheader("Database")
        database_url = st.text_input(
            "Database URL",
            value="postgresql://localhost/markov_chains",
            help="PostgreSQL connection string (e.g., postgresql://user:password@host/database)"
        )
        
        # Try to get engine
        try:
            engine = get_db_engine(database_url)
        except:
            engine = None
        
        if st.button("Test Connection"):
            with st.spinner("Testing connection..."):
                try:
                    test_engine = create_database_engine(database_url)
                    st.success("✓ Connection successful!")
                    test_engine.dispose()
                except Exception as e:
                    st.error(f"Connection failed: {e}")
        
        st.markdown("---")
        
        # Database management
        st.subheader("Database Management")
        
        # Check if schema is initialized
        schema_initialized = False
        if engine:
            try:
                session_check = get_session(engine)
                # Try to query a table that should exist
                session_check.query(Component).limit(1).all()
                schema_initialized = True
                session_check.close()
            except:
                schema_initialized = False
        
        if not schema_initialized:
            st.warning("⚠️ Database schema not initialized. Click 'Initialize Schema' below.")
        
        # Initialize/Migrate Schema - standalone button
            if st.button("🔄 Initialize/Migrate Schema", type="primary" if not schema_initialized else "secondary", use_container_width=True):
                with st.spinner("Initializing/migrating database schema..."):
                    try:
                        engine = get_db_engine(database_url)
                        if engine:
                            init_database(engine, database_url, reset=False)
                            st.success("✅ Schema initialized/migrated successfully!")
                            st.info("💡 This creates/updates database tables. Use 'Create Initial Data' below to populate with factory data.")
                            st.cache_resource.clear()
                            st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")
                        import traceback
                        st.code(traceback.format_exc())
        
        st.markdown("---")
        
        # Reset Database - separate section
        st.caption("⚠️ **Danger Zone** - Use with caution")
        if st.button("🗑️ Reset Database", type="secondary", use_container_width=True, help="⚠️ WARNING: This will delete ALL data!"):
                if st.session_state.get('confirm_reset', False):
                    with st.spinner("Resetting database (deleting all data)..."):
                        try:
                            engine = get_db_engine(database_url)
                            if engine:
                                init_database(engine, database_url, reset=True)
                                st.success("✅ Database reset successfully!")
                                st.cache_resource.clear()
                                st.session_state.confirm_reset = False
                                st.rerun()
                        except Exception as e:
                            st.error(f"Error: {e}")
                            import traceback
                            st.code(traceback.format_exc())
                else:
                    st.session_state.confirm_reset = True
                    st.warning("⚠️ Click again to confirm database reset (this deletes ALL data!)")
        
        st.markdown("---")
        st.caption("**Initialize Schema** creates/updates database tables. **Create Initial Data** populates actual factory data (machines, moulds, relationships).")
        
        if st.button("🌱 Create Initial Data (from Mermaid Graph)", use_container_width=True):
            with st.spinner("Seeding database from production_flow.txt..."):
                try:
                    engine = get_db_engine(database_url)
                    if engine:
                        session = get_session(engine)
                        create_initial_data(session)
                        
                        # Verify data was created
                        machine_count = session.query(Machine).count()
                        mould_count = session.query(Mould).count()
                        machine_mould_count = session.query(MachineMould).count()
                        
                        session.close()
                        
                        if machine_count == 0 or mould_count == 0:
                            st.error(f"⚠️ Seed completed but no data found! Machines: {machine_count}, Moulds: {mould_count}")
                            st.info("💡 Check if production_flow.txt exists and has valid Mermaid graph format.")
                        else:
                            st.success(f"✅ Initial factory data created: {machine_count} machines, {mould_count} moulds, {machine_mould_count} relationships")
                            st.info("💡 Machines, moulds, and relationships have been populated. You may need to update cycle times and cavitation from actual production data.")
                        
                        st.cache_resource.clear()
                        st.rerun()
                except Exception as e:
                    st.error(f"Error creating initial data: {e}")
                    import traceback
                    st.code(traceback.format_exc())
                    st.info("💡 Make sure production_flow.txt exists in the project root directory.")
    
    # Main content area
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "📊 Simulation", "📈 Results", "🔍 Analysis", "🗄️ Data Management", "📥📤 Import/Export", "ℹ️ About"
    ])
    
    with tab1:
        st.header("Run Simulation")
        
        if not engine:
            st.error("⚠️ Database connection required. Please configure database in sidebar.")
            st.info("💡 Go to the sidebar to configure your database connection.")
        else:
            # Get components
            components = []
            try:
                migrate_enum_values(engine)
                session_temp = get_session(engine)
                components = session_temp.query(Component).all()
                session_temp.close()
            except Exception as e:
                if "does not exist" in str(e) or "relation" in str(e).lower():
                    st.warning("⚠️ Database schema not initialized. Go to sidebar and click 'Initialize Schema'.")
                elif "LookupError" in str(type(e).__name__) or "enum" in str(e).lower():
                    st.warning("⚠️ Database has old enum values. Go to sidebar and click 'Initialize Schema'.")
                else:
                    st.error(f"Database error: {e}")
                    import traceback
                    st.code(traceback.format_exc())
            
            if not components:
                st.warning("⚠️ No components found. Please create components in Data Management tab first.")
                st.info("💡 Go to the '🗄️ Data Management' tab to add components.")
            else:
                # Component selection and demand configuration
                st.subheader("1. Select Components & Set Quantity to Produce")
        
        # Initialize session state for selected components
        if 'selected_components' not in st.session_state:
            st.session_state.selected_components = {}
        
        # Load last simulation's component selections from database
        if 'last_simulation_loaded' not in st.session_state:
            try:
                session_temp = get_session(engine)
                from models import ComponentDemand
                
                # Get the most recent simulation config
                last_config = session_temp.query(SimulationConfig).order_by(
                    SimulationConfig.created_at.desc()
                ).first()
                
                if last_config:
                    # Get all component demands for this config
                    component_demands = session_temp.query(ComponentDemand).filter_by(
                        config_id=last_config.id
                    ).all()
                    
                    if component_demands:
                        # Populate session state with last simulation's selections
                        for cd in component_demands:
                            # Verify component still exists
                            component = session_temp.query(Component).filter_by(id=cd.component_id).first()
                            if component:
                                st.session_state.selected_components[cd.component_id] = cd.demand
                        
                        st.session_state.last_simulation_loaded = True
                        st.info(f"📋 Loaded component selections from last simulation (Config: {last_config.name})")
                
                session_temp.close()
            except Exception as e:
                # Silently fail if there's an error loading last simulation
                st.session_state.last_simulation_loaded = True
                pass
        
        # Component selection
        available_components = {c.id: c for c in components}
        
        # Build component options, using session state values if available
        component_options = []
        component_option_to_id = {}
        for c in components:
            # Use session state value if available (from last simulation), otherwise use DB demand
            demand_val = st.session_state.selected_components.get(c.id, c.demand if c.demand else None)
            if demand_val is not None and demand_val > 0:
                option_text = f"{c.name} ({demand_val:,.0f})"
            else:
                option_text = f"{c.name} (Not set)"
            component_options.append(option_text)
            component_option_to_id[option_text] = c.id
        
        # Build default selection from session state (last simulation's selections)
        default_selected = []
        for c in components:
            if c.id in st.session_state.selected_components:
                demand_val = st.session_state.selected_components[c.id]
                if demand_val and demand_val > 0:
                    # Find the matching option text
                    for opt in component_options:
                        if opt.startswith(f"{c.name} (") and opt not in default_selected:
                            default_selected.append(opt)
                            break
        
        selected_component_names = st.multiselect(
            "Select Components",
            options=component_options,
            default=default_selected if default_selected else None,
            help="Select one or more components to simulate. You can edit the quantity to produce for each component below. Components from your last simulation are pre-selected."
        )
        
        # Update selected components dict
        selected_component_ids = []
        for name in selected_component_names:
            # Extract component ID from the option text
            if name in component_option_to_id:
                cid = component_option_to_id[name]
                selected_component_ids.append(cid)
                # Preserve session state value if it exists (from last simulation), otherwise use component demand
                if cid not in st.session_state.selected_components:
                    # Extract quantity from option text or use component demand
                    import re
                    match = re.search(r'\(([\d,]+)\)', name)
                    if match:
                        qty_str = match.group(1).replace(',', '')
                        try:
                            st.session_state.selected_components[cid] = float(qty_str)
                        except:
                            component = available_components[cid]
                            st.session_state.selected_components[cid] = component.demand if component.demand else 0.0
                    else:
                        component = available_components[cid]
                        st.session_state.selected_components[cid] = component.demand if component.demand else 0.0
        
        # Remove components that are no longer selected
        st.session_state.selected_components = {
            cid: demand for cid, demand in st.session_state.selected_components.items()
            if cid in selected_component_ids
        }
        
        if not selected_component_ids:
            st.info("👆 Select at least one component to continue.")
        else:
            # Editable quantity to produce for each selected component
            st.subheader("2. Configure Quantity to Produce per Component")
        component_demands = {}
        for cid in selected_component_ids:
            component = available_components[cid]
            default_demand = st.session_state.selected_components.get(cid, component.demand if component.demand else 0.0)
            demand = st.number_input(
                f"{component.name} - Quantity to Produce",
                min_value=0.0,
                max_value=100000000.0,
                value=float(default_demand),
                step=1000.0,
                format="%.0f",
                key=f"demand_{cid}",
                help=f"Total quantity to produce (time period controlled by Simulation Days below)"
            )
            component_demands[cid] = demand
        
        # Display component summary
        st.subheader("3. Component Summary")
        component_data = []
        for cid in selected_component_ids:
            component = available_components[cid]
            demand_value = component_demands[cid]
            component_data.append({
                'Component': component.name,
                'Quantity to Produce': f"{demand_value:,.0f}",
                'Is Intermediate (WIP)': 'Yes' if component.is_intermediate else 'No',
                'Initial Stock': f"{component.initial_stock:,.0f}" if component.is_intermediate else 'N/A'
            })
        
        df_components = pd.DataFrame(component_data)
        st.dataframe(df_components, use_container_width=True, hide_index=True)
        
        st.markdown("---")
        
        # Simulation parameters
        st.subheader("4. Simulation Parameters")
        col1, col2 = st.columns(2)
        with col1:
            days = st.number_input(
                "Simulation Days",
                min_value=30,
                max_value=720,
                value=360,
                step=30
            )
        with col2:
            runs = st.number_input(
                "Monte Carlo Runs",
                min_value=100,
                max_value=5000,
                value=1000,
                step=100
            )
        
        warm_start = st.checkbox(
            "Warm start (machines at operating temp at t=0)",
            value=True,
            help="If unchecked, thermal machines start at 0°C and must heat up before producing."
        )
        
        with st.expander("Power & stochastic parameters", expanded=False):
            st.caption("Failure probability and outage duration from UI; average duration from DowntimeEvent data when available.")
            pp_col1, pp_col2 = st.columns(2)
            with pp_col1:
                power_failure_probability = st.number_input(
                    "Power failure probability (per 10‑min check)",
                    min_value=0.0,
                    max_value=0.5,
                    value=0.01,
                    step=0.001,
                    format="%.3f",
                    help="Probability of a power cut at each 10‑minute check (e.g. 0.01 = 1%)."
                )
                default_outage_duration_minutes = st.number_input(
                    "Default outage duration (min)",
                    min_value=5.0,
                    max_value=120.0,
                    value=30.0,
                    step=5.0,
                    help="Average outage length when not inferred from history."
                )
                outage_duration_min_minutes = st.number_input(
                    "Min outage duration (min)",
                    min_value=1.0,
                    max_value=60.0,
                    value=10.0,
                    step=1.0,
                    help="Minimum duration of any outage."
                )
            with pp_col2:
                outage_variation_min = st.number_input(
                    "Outage duration variation (min multiplier)",
                    min_value=0.1,
                    max_value=1.0,
                    value=0.5,
                    step=0.1,
                    format="%.1f",
                    help="Actual duration = average × uniform(min, max)."
                )
                outage_variation_max = st.number_input(
                    "Outage duration variation (max multiplier)",
                    min_value=1.0,
                    max_value=3.0,
                    value=1.5,
                    step=0.1,
                    format="%.1f",
                )
            power_params = {
                "probability_of_failure": power_failure_probability,
                "default_outage_duration_minutes": default_outage_duration_minutes,
                "outage_duration_variation_min": outage_variation_min,
                "outage_duration_variation_max": outage_variation_max,
                "outage_duration_min_minutes": outage_duration_min_minutes,
            }
        
        # Calculate total demand (sum of all component demands)
        total_demand = sum(component_demands.values())
        
        st.markdown("---")
        st.subheader("5. Run Simulation")
        
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Horizon (min)", f"{days * 24 * 60:,}")
        with col2:
            st.metric("Total Quantity to Produce", f"{total_demand:,.0f}")
        with col3:
            st.metric("Monte Carlo Runs", f"{runs:,}")
        
        if st.button("🚀 Run Simulation", type="primary", use_container_width=True):
            try:
                engine_sim = get_db_engine(database_url)
                if not engine_sim:
                    st.error("Database connection failed. Please check your connection settings.")
                else:
                    session = get_session(engine_sim)
                    progress_bar = st.progress(0.0)
                    status_placeholder = st.empty()

                    def on_progress(run_num, total, elapsed_sec):
                        progress_bar.progress(run_num / total, text=f"Run {run_num}/{total} — {elapsed_sec:.0f}s elapsed")

                    try:
                            # Create simulation config
                            config = SimulationConfig(
                                name=f"Streamlit Simulation - Components={len(selected_component_ids)}",
                                simulation_days=days,
                                monte_carlo_runs=runs
                            )
                            session.add(config)
                            session.commit()
                            session.refresh(config)
                            
                            # Save component demands to ComponentDemand table
                            from models import ComponentDemand
                            for cid, demand_value in component_demands.items():
                                # Check if ComponentDemand already exists for this config/component
                                existing = session.query(ComponentDemand).filter_by(
                                    config_id=config.id,
                                    component_id=cid
                                ).first()
                                
                                if existing:
                                    existing.demand = demand_value
                                else:
                                    component_demand = ComponentDemand(
                                        config_id=config.id,
                                        component_id=cid,
                                        demand=demand_value
                                    )
                                    session.add(component_demand)
                            
                            # Also update component.demand in the Component table
                            for cid, demand_value in component_demands.items():
                                component = session.query(Component).filter_by(id=cid).first()
                                if component and component.demand != demand_value:
                                    component.demand = demand_value
                                    session.add(component)
                            
                            session.commit()
                            
                            # Run simulation
                            runner = MonteCarloRunner(
                                session, config,
                                warm_start=warm_start,
                                power_params=power_params,
                            )
                            results = runner.run(save_results=True, progress_callback=on_progress)

                            progress_bar.progress(1.0, text="Done")
                            status_placeholder.empty()

                            # Store results
                            st.session_state.simulation_results = results
                            st.session_state.analysis = results['analysis']

                            st.success("✅ Simulation completed! Component demand values saved to database.")
                            st.rerun()
                    finally:
                        session.close()
            except Exception as e:
                st.error(f"Simulation error: {e}")
                import traceback
                st.code(traceback.format_exc())
    
    with tab2:
        st.header("Simulation Results")
        
        if st.session_state.simulation_results is None:
            st.info("👆 Run a simulation first to see results.")
        else:
            results = st.session_state.simulation_results
            summary = results['summary']
            analysis = results['analysis']
            
            # Key metrics
            demand_display = analysis.get('demand', 0) or (results['simulation_results'][0]['total_demand'] if results.get('simulation_results') else 0)
            col1, col2, col3, col4, col5 = st.columns(5)
            with col1:
                st.metric("Total Runs", f"{summary['total_runs']:,}")
            with col2:
                st.metric("Success Rate", f"{summary['success_rate']:.1f}%")
            with col3:
                st.metric("Runs Meeting Demand", f"{summary['runs_meeting_demand']:,}")
            with col4:
                st.metric("Demand", f"{demand_display:,.0f}")
            with col5:
                if 'p10_production' in analysis:
                    st.metric("P10 Production", f"{analysis['p10_production']:,.0f}")
            
            st.markdown("---")
            
            if 'simulation_results' in results:
                productions = [r['total_production'] for r in results['simulation_results']]
                demands = [r['total_demand'] for r in results['simulation_results']]
                demand_val = demands[0] if demands else analysis.get('demand', 0)
                
                # Row 1: Production distribution histogram + Box plot
                col1, col2 = st.columns(2)
                with col1:
                    st.subheader("Production Distribution")
                    fig_hist = px.histogram(
                        x=productions,
                        nbins=50,
                        labels={'x': 'Total Production (units)', 'y': 'Frequency'},
                        title="Production Distribution Across All Runs"
                    )
                    if demand_val:
                        fig_hist.add_vline(
                            x=demand_val,
                            line_dash="dash",
                            line_color="red",
                            annotation_text="Demand"
                        )
                    st.plotly_chart(fig_hist, use_container_width=True)
                with col2:
                    st.subheader("Production Box Plot")
                    fig_box = px.box(
                        y=productions,
                        labels={'y': 'Total Production (units)'},
                        title="Spread of Production Across Runs"
                    )
                    if demand_val:
                        fig_box.add_hline(y=demand_val, line_dash="dash", line_color="red")
                    st.plotly_chart(fig_box, use_container_width=True)
                
                # Row 2: Extended percentiles + Sample runs table
                col1, col2 = st.columns(2)
                with col1:
                    st.subheader("Production Percentiles")
                    s = pd.Series(productions)
                    df_stats = pd.DataFrame({
                        'Percentile': ['Min', 'P5', 'P10', 'P25', 'P50 (Median)', 'P75', 'P90', 'P95', 'Max'],
                        'Production (units)': [
                            min(productions),
                            s.quantile(0.05),
                            s.quantile(0.10),
                            s.quantile(0.25),
                            s.quantile(0.50),
                            s.quantile(0.75),
                            s.quantile(0.90),
                            s.quantile(0.95),
                            max(productions)
                        ]
                    })
                    st.dataframe(df_stats.style.format({'Production (units)': '{:,.0f}'}), use_container_width=True, hide_index=True)
                with col2:
                    st.subheader("Sample of Runs (first 30)")
                    sample = results['simulation_results'][:30]
                    df_runs = pd.DataFrame([
                        {
                            'Run': i + 1,
                            'Production': r['total_production'],
                            'Demand': r['total_demand'],
                            'Met?': 'Yes' if r['demand_met'] else 'No',
                            'Shortfall': max(0, r['total_demand'] - r['total_production']) if not r['demand_met'] else 0
                        }
                        for i, r in enumerate(sample)
                    ])
                    st.dataframe(df_runs.style.format({'Production': '{:,.0f}', 'Demand': '{:,.0f}', 'Shortfall': '{:,.0f}'}), use_container_width=True, hide_index=True)
                
                # Row 3: Downtime breakdown (avg minutes)
                st.subheader("Average Downtime Breakdown (minutes)")
                avg_elec = analysis.get('avg_electronic_wait_minutes', 0) or 0
                avg_therm = analysis.get('avg_thermal_wait_minutes', 0) or 0
                avg_starv = analysis.get('avg_material_starvation_minutes', 0) or 0
                if avg_elec + avg_therm + avg_starv > 0:
                    fig_downtime = go.Figure(data=[
                        go.Bar(name='Electronic wait', x=['Downtime'], y=[avg_elec], marker_color='#1f77b4'),
                        go.Bar(name='Thermal wait', x=['Downtime'], y=[avg_therm], marker_color='#ff7f0e'),
                        go.Bar(name='Material starvation', x=['Downtime'], y=[avg_starv], marker_color='#2ca02c'),
                    ])
                    fig_downtime.update_layout(barmode='stack', yaxis_title='Minutes', title='Stacked Average Wait Times')
                    st.plotly_chart(fig_downtime, use_container_width=True)
                else:
                    st.caption("No significant downtime breakdown in this run.")
                
                # Row 4: Shortfall distribution (runs that missed demand)
                shortfalls = [max(0, r['total_demand'] - r['total_production']) for r in results['simulation_results'] if not r['demand_met']]
                if shortfalls:
                    st.subheader("Shortfall When Demand Not Met")
                    fig_short = px.histogram(
                        x=shortfalls,
                        nbins=30,
                        labels={'x': 'Shortfall (units)', 'y': 'Number of runs'},
                        title="Distribution of Production Shortfall (runs that missed demand)"
                    )
                    st.plotly_chart(fig_short, use_container_width=True)
                
                st.markdown("---")
            
            # Machine statistics
            if 'machine_statistics' in results.get('simulation_results', [{}])[0]:
                st.subheader("Machine Performance")
                machine_stats = []
                for run_result in results['simulation_results']:
                    for machine_id, stats in run_result['machine_statistics'].items():
                        machine_stats.append({
                            'Machine': stats['name'],
                            'Type': stats['machine_type'],
                            'Production': stats['total_production'],
                            'Efficiency': stats['efficiency_pct'],
                            'Electronic Wait': stats['total_electronic_wait_minutes'],
                            'Thermal Wait': stats['total_thermal_wait_minutes'],
                            'Material Starvation': stats.get('total_material_starvation_minutes', 0)
                        })
                
                df_machines = pd.DataFrame(machine_stats)
                if not df_machines.empty:
                    df_agg = df_machines.groupby('Machine').agg({
                        'Production': 'mean',
                        'Efficiency': 'mean',
                        'Electronic Wait': 'mean',
                        'Thermal Wait': 'mean',
                        'Material Starvation': 'mean'
                    }).reset_index()
                    st.dataframe(df_agg, use_container_width=True)
    
    with tab3:
        st.header("Gap Analysis & Recommendations")
        
        if st.session_state.analysis is None:
            st.info("👆 Run a simulation first to see analysis.")
        else:
            analysis = st.session_state.analysis
            
            if analysis['status'] == 'success':
                st.success("✅ Production capacity is sufficient! No bottlenecks identified.")
                if 'p10_production' in analysis:
                    st.metric("P10 Production", f"{analysis['p10_production']:,.0f}")
                    st.metric("Demand", f"{analysis['demand']:,.0f}")
            else:
                # Show shortfall
                col1, col2, col3 = st.columns(3)
                with col1:
                    st.metric("P10 Production", f"{analysis.get('p10_production', 0):,.0f}")
                with col2:
                    st.metric("Demand", f"{analysis.get('demand', 0):,.0f}")
                with col3:
                    shortfall = analysis.get('shortfall', 0)
                    st.metric("Shortfall", f"{shortfall:,.0f}", delta=f"{(shortfall/analysis.get('demand', 1)*100):.1f}%")
                
                st.markdown("---")
                
                # Bottleneck metrics
                st.subheader("Bottleneck Analysis")
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.metric(
                        "Electronic Wait",
                        f"{analysis.get('avg_electronic_wait_minutes', 0):.1f} min",
                        help="Time spent waiting for electronic reboots"
                    )
                with col2:
                    st.metric(
                        "Thermal Wait",
                        f"{analysis.get('avg_thermal_wait_minutes', 0):.1f} min",
                        help="Time spent waiting for thermal recovery"
                    )
                with col3:
                    st.metric(
                        "Material Starvation",
                        f"{analysis.get('avg_material_starvation_minutes', 0):.1f} min",
                        help="Time spent waiting for WIP buffer to refill"
                    )
                with col4:
                    st.metric(
                        "Total Downtime",
                        f"{analysis.get('avg_downtime_minutes', 0):.1f} min",
                        help="Total machine downtime"
                    )
                
                st.markdown("---")
                
                # Recommendations
                st.subheader("Purchase Recommendations")
                if 'recommendations' in analysis and analysis['recommendations']:
                    for i, rec in enumerate(analysis['recommendations'], 1):
                        priority_class = f"recommendation-{rec['priority']}"
                        st.markdown(f'<div class="{priority_class}">', unsafe_allow_html=True)
                        st.markdown(f"### {i}. {rec['type']} (Priority: {rec['priority'].upper()})")
                        st.write(f"**Reason:** {rec['reason']}")
                        if 'affected_machines' in rec:
                            st.write(f"**Affected Machines:** {', '.join(rec['affected_machines'])}")
                        if 'estimated_impact' in rec:
                            st.write(f"**Estimated Impact:** {rec['estimated_impact']}")
                        if 'cost_effectiveness' in rec:
                            st.write(f"**Cost Analysis:** {rec['cost_effectiveness']}")
                        st.markdown('</div>', unsafe_allow_html=True)
                else:
                    st.info("No specific recommendations available.")
    
    with tab4:
        st.header("🗄️ Data Management")
        st.markdown("Manage components, machines, moulds, process flows, and mould inventory.")
        
        # Get engine from database_url (in case it wasn't set in sidebar)
        if not engine and database_url:
            try:
                engine = get_db_engine(database_url)
            except:
                engine = None
        
        if not engine:
            st.error("⚠️ Database connection required. Please configure database in sidebar.")
            st.info("Enter your PostgreSQL connection string in the sidebar and click 'Test Connection'.")
            st.stop()
        
        data_tab1, data_tab2, data_tab3, data_tab4, data_tab5 = st.tabs([
            "🔧 Components", "⚙️ Machines", "🔩 Moulds", "🔄 Process Flows", "📊 Mould Assignments"
        ])
        
        try:
            session = get_session(engine)
            
            # Debug: Show database counts
            with st.expander("🔍 Database Status (Debug)", expanded=False):
                try:
                    machine_count = session.query(Machine).count()
                    mould_count = session.query(Mould).count()
                    component_count = session.query(Component).count()
                    machine_mould_count = session.query(MachineMould).count()
                    
                    col1, col2, col3, col4 = st.columns(4)
                    with col1:
                        st.metric("Machines", machine_count)
                    with col2:
                        st.metric("Moulds", mould_count)
                    with col3:
                        st.metric("Components", component_count)
                    with col4:
                        st.metric("Relationships", machine_mould_count)
                    
                    if machine_count > 0:
                        st.success(f"✅ Database has {machine_count} machines")
                    else:
                        st.warning("⚠️ No machines found in database")
                except Exception as e:
                    st.error(f"Error checking database: {e}")
            
            # Add a refresh button to clear cache and reload
            col1, col2 = st.columns([3, 1])
            with col2:
                if st.button("🔄 Refresh Data", help="Refresh data from database"):
                    st.cache_resource.clear()
                    st.rerun()
            
            with data_tab1:
                try:
                    show_components_management(session)
                except Exception as e:
                    st.error(f"Error in Components management: {e}")
                    import traceback
                    st.code(traceback.format_exc())
            
            with data_tab2:
                try:
                    show_machines_management(session)
                except Exception as e:
                    st.error(f"Error in Machines management: {e}")
                    import traceback
                    st.code(traceback.format_exc())
            
            with data_tab3:
                try:
                    show_moulds_management(session)
                except Exception as e:
                    st.error(f"Error in Moulds management: {e}")
                    import traceback
                    st.code(traceback.format_exc())
            
            with data_tab4:
                try:
                    show_component_process_management(session)
                except Exception as e:
                    st.error(f"Error in Process Flows management: {e}")
                    import traceback
                    st.code(traceback.format_exc())
            
            with data_tab5:
                try:
                    st.header("📊 Mould Assignments")
                    st.markdown("View which moulds are currently assigned to which machines.")
                    st.info("💡 Mould assignments are managed automatically by the simulation based on process flows and availability.")
                    
                    assignments = session.query(MouldAssignment).filter_by(is_active=True).all()
                    if assignments:
                        assignment_data = []
                        for a in assignments:
                            machine = session.query(Machine).filter_by(id=a.machine_id).first()
                            mould = session.query(Mould).filter_by(id=a.mould_id).first()
                            assignment_data.append({
                                'ID': a.id,
                                'Machine': machine.name if machine else 'N/A',
                                'Mould': mould.name if mould else 'N/A',
                                'Assigned At': a.assigned_at.strftime('%Y-%m-%d %H:%M') if a.assigned_at else 'N/A'
                            })
                        df = pd.DataFrame(assignment_data)
                        st.dataframe(df, use_container_width=True, hide_index=True)
                    else:
                        st.info("No active mould assignments. Assignments are created during simulation.")
                except Exception as e:
                    st.error(f"Error in Mould Assignments: {e}")
                    import traceback
                    st.code(traceback.format_exc())
        except Exception as e:
            st.error(f"Error connecting to database: {e}")
            import traceback
            st.code(traceback.format_exc())
        finally:
            if 'session' in locals():
                session.close()
    
    with tab5:
        # Import/Export Data
        st.header("📥📤 Data Import/Export")
        st.markdown("""
        Import or export your factory data in Mermaid or JSON format.
        - **Export**: Download current database state for backup or editing
        - **Import**: Load data from file or paste inline (replaces existing data)
        """)
        
        if not engine:
            st.error("⚠️ Database connection required. Please configure database in sidebar.")
            st.info("💡 Go to the sidebar to configure your database connection.")
        else:
            # Export Section
            st.subheader("📤 Export Data")
            col_exp1, col_exp2 = st.columns(2)
            
            with col_exp1:
                if st.button("📥 Export as Mermaid", use_container_width=True, type="primary"):
                    try:
                        session = get_session(engine)
                        mermaid_content = export_to_mermaid(session)
                        session.close()
                        
                        st.download_button(
                            label="⬇️ Download Mermaid File",
                            data=mermaid_content,
                            file_name="production_flow_export.txt",
                            mime="text/plain",
                            use_container_width=True
                        )
                        st.success("✅ Mermaid export ready!")
                        with st.expander("📋 Preview Mermaid Export"):
                            st.code(mermaid_content, language="text")
                    except Exception as e:
                        st.error(f"Export error: {e}")
                        import traceback
                        st.code(traceback.format_exc())
            
            with col_exp2:
                if st.button("📥 Export as JSON", use_container_width=True, type="primary"):
                    try:
                        session = get_session(engine)
                        json_content = export_to_json_string(session)
                        session.close()
                        
                        st.download_button(
                            label="⬇️ Download JSON File",
                            data=json_content,
                            file_name="factory_data_export.json",
                            mime="application/json",
                            use_container_width=True
                        )
                        st.success("✅ JSON export ready!")
                        with st.expander("📋 Preview JSON Export"):
                            st.code(json_content, language="json")
                    except Exception as e:
                        st.error(f"Export error: {e}")
                        import traceback
                        st.code(traceback.format_exc())
            
            st.markdown("---")
            
            # Import Section
            st.subheader("📥 Import Data")
            st.caption("⚠️ **Warning**: Importing will replace existing data. Make sure to export first if you want to keep a backup.")
            
            import_tab1, import_tab2 = st.tabs(["📄 File Upload", "📝 Inline Paste"])
            
            with import_tab1:
                st.markdown("### Upload Mermaid or JSON File")
                
                uploaded_file = st.file_uploader(
                    "Choose a file",
                    type=['txt', 'mmd', 'json'],
                    help="Upload a Mermaid (.txt, .mmd) or JSON (.json) file"
                )
                
                if uploaded_file is not None:
                    file_content = uploaded_file.read().decode('utf-8')
                    file_ext = uploaded_file.name.split('.')[-1].lower()
                    
                    if st.button("🔄 Import from File", type="primary", use_container_width=True):
                        try:
                            if file_ext in ['txt', 'mmd']:
                                # Save to temporary file and import
                                import tempfile
                                import os
                                with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as tmp:
                                    tmp.write(file_content)
                                    tmp_path = tmp.name
                                
                                session = get_session(engine)
                                seed_database(session, tmp_path)
                                session.commit()
                                session.close()
                                os.unlink(tmp_path)
                                
                                st.success("✅ Mermaid file imported successfully!")
                                st.info("💡 Data has been loaded. You may need to refresh or reinitialize the schema.")
                                st.cache_resource.clear()
                                st.rerun()
                            elif file_ext == 'json':
                                # Import from JSON
                                data = json.loads(file_content)
                                session = get_session(engine)
                                
                                # Import machines
                                from models import MachineType
                                for machine_data in data.get('machines', []):
                                    machine = session.query(Machine).filter_by(name=machine_data['name']).first()
                                    if machine:
                                        # Update existing
                                        for key, value in machine_data.items():
                                            if key != 'id' and hasattr(machine, key):
                                                if isinstance(value, str) and key == 'machine_type':
                                                    value = MachineType(value)
                                                setattr(machine, key, value)
                                    else:
                                        # Create new
                                        machine_type = MachineType(machine_data['machine_type']) if isinstance(machine_data['machine_type'], str) else machine_data['machine_type']
                                        machine = Machine(
                                            name=machine_data['name'],
                                            machine_type=machine_type,
                                            cycle_time_seconds=machine_data.get('cycle_time_seconds', 0),
                                            electronic_wait_minutes=machine_data.get('electronic_wait_minutes', 0),
                                            preheat_target_temp=machine_data.get('preheat_target_temp', 0),
                                            heat_rate=machine_data.get('heat_rate', 0),
                                            decay_rate=machine_data.get('decay_rate', 0)
                                        )
                                        session.add(machine)
                                
                                # Import moulds
                                from models import RunnerType
                                for mould_data in data.get('moulds', []):
                                    mould = session.query(Mould).filter_by(name=mould_data['name']).first()
                                    if mould:
                                        # Update existing
                                        for key, value in mould_data.items():
                                            if key != 'id' and hasattr(mould, key):
                                                if isinstance(value, str) and key == 'runner_type' and value:
                                                    value = RunnerType(value)
                                                setattr(mould, key, value)
                                    else:
                                        # Create new
                                        runner_type = None
                                        if mould_data.get('runner_type'):
                                            runner_type = RunnerType(mould_data['runner_type']) if isinstance(mould_data['runner_type'], str) else mould_data['runner_type']
                                        
                                        mould = Mould(
                                            name=mould_data['name'],
                                            cavitation=mould_data.get('cavitation', 1),
                                            runner_type=runner_type,
                                            is_hot_runner=mould_data.get('is_hot_runner', False),
                                            mould_group=mould_data.get('mould_group'),
                                            copy_number=mould_data.get('copy_number')
                                        )
                                        session.add(mould)
                                
                                # Import components
                                for component_data in data.get('components', []):
                                    component = session.query(Component).filter_by(name=component_data['name']).first()
                                    if component:
                                        # Update existing
                                        for key, value in component_data.items():
                                            if key != 'id' and hasattr(component, key):
                                                setattr(component, key, value)
                                    else:
                                        # Create new
                                        component = Component(
                                            name=component_data['name'],
                                            is_intermediate=component_data.get('is_intermediate', False),
                                            initial_stock=component_data.get('initial_stock', 0),
                                            demand=component_data.get('demand', 0)
                                        )
                                        session.add(component)
                                
                                session.commit()
                                session.close()
                                
                                st.success("✅ JSON file imported successfully!")
                                st.info("💡 Data has been loaded. You may need to refresh.")
                                st.cache_resource.clear()
                                st.rerun()
                        except Exception as e:
                            st.error(f"Import error: {e}")
                            import traceback
                            st.code(traceback.format_exc())
                    
                    # Preview
                    with st.expander("📋 Preview File Content"):
                        if file_ext in ['txt', 'mmd']:
                            st.code(file_content, language="text")
                        else:
                            try:
                                json_data = json.loads(file_content)
                                st.json(json_data)
                            except:
                                st.code(file_content, language="text")
            
            with import_tab2:
                st.markdown("### Paste Mermaid or JSON Inline")
                st.caption("💡 Similar to AWS console - paste your data directly here")
                
                import_format = st.radio(
                    "Import Format",
                    ["Mermaid", "JSON"],
                    horizontal=True
                )
                
                if import_format == "Mermaid":
                    mermaid_text = st.text_area(
                        "Paste Mermaid Graph",
                        height=300,
                        placeholder="---\nconfig:\n  layout: elk\n---\ngraph LR\n    ...",
                        help="Paste your Mermaid graph here"
                    )
                    
                    if mermaid_text and st.button("🔄 Import Mermaid", type="primary", use_container_width=True):
                        try:
                            import tempfile
                            import os
                            with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as tmp:
                                tmp.write(mermaid_text)
                                tmp_path = tmp.name
                            
                            session = get_session(engine)
                            seed_database(session, tmp_path)
                            session.commit()
                            session.close()
                            os.unlink(tmp_path)
                            
                            st.success("✅ Mermaid data imported successfully!")
                            st.info("💡 Data has been loaded. You may need to refresh or reinitialize the schema.")
                            st.cache_resource.clear()
                            st.rerun()
                        except Exception as e:
                            st.error(f"Import error: {e}")
                            import traceback
                            st.code(traceback.format_exc())
                
                else:  # JSON
                    json_text = st.text_area(
                        "Paste JSON Data",
                        height=300,
                        placeholder='{\n  "machines": [...],\n  "moulds": [...],\n  ...\n}',
                        help="Paste your JSON data here"
                    )
                    
                    if json_text and st.button("🔄 Import JSON", type="primary", use_container_width=True):
                        try:
                            data = json.loads(json_text)
                            session = get_session(engine)
                            
                            # Import logic (similar to file upload)
                            # Import machines
                            from models import MachineType, RunnerType
                            for machine_data in data.get('machines', []):
                                machine = session.query(Machine).filter_by(name=machine_data['name']).first()
                                if machine:
                                    for key, value in machine_data.items():
                                        if key != 'id' and hasattr(machine, key):
                                            if isinstance(value, str) and key == 'machine_type':
                                                value = MachineType(value)
                                            setattr(machine, key, value)
                                else:
                                    machine_type = MachineType(machine_data['machine_type']) if isinstance(machine_data['machine_type'], str) else machine_data['machine_type']
                                    machine = Machine(
                                        name=machine_data['name'],
                                        machine_type=machine_type,
                                        has_ups=machine_data.get('has_ups', False),
                                        cycle_time_seconds=machine_data.get('cycle_time_seconds', 0),
                                        electronic_wait_minutes=machine_data.get('electronic_wait_minutes', 0),
                                        preheat_target_temp=machine_data.get('preheat_target_temp', 0),
                                        heat_rate=machine_data.get('heat_rate', 0),
                                        decay_rate=machine_data.get('decay_rate', 0)
                                    )
                                    session.add(machine)
                            
                            # Import moulds
                            for mould_data in data.get('moulds', []):
                                mould = session.query(Mould).filter_by(name=mould_data['name']).first()
                                if mould:
                                    for key, value in mould_data.items():
                                        if key != 'id' and hasattr(mould, key):
                                            if isinstance(value, str) and key == 'runner_type' and value:
                                                value = RunnerType(value)
                                            setattr(mould, key, value)
                                else:
                                    runner_type = None
                                    if mould_data.get('runner_type'):
                                        runner_type = RunnerType(mould_data['runner_type']) if isinstance(mould_data['runner_type'], str) else mould_data['runner_type']
                                    
                                    mould = Mould(
                                        name=mould_data['name'],
                                        cavitation=mould_data.get('cavitation', 1),
                                        runner_type=runner_type,
                                        is_hot_runner=mould_data.get('is_hot_runner', False),
                                        mould_group=mould_data.get('mould_group'),
                                        copy_number=mould_data.get('copy_number')
                                    )
                                    session.add(mould)
                            
                            # Import components
                            for component_data in data.get('components', []):
                                component = session.query(Component).filter_by(name=component_data['name']).first()
                                if component:
                                    for key, value in component_data.items():
                                        if key != 'id' and hasattr(component, key):
                                            setattr(component, key, value)
                                else:
                                    component = Component(
                                        name=component_data['name'],
                                        is_intermediate=component_data.get('is_intermediate', False),
                                        initial_stock=component_data.get('initial_stock', 0),
                                        demand=component_data.get('demand', 0)
                                    )
                                    session.add(component)
                            
                            session.commit()
                            session.close()
                            
                            st.success("✅ JSON data imported successfully!")
                            st.info("💡 Data has been loaded. You may need to refresh.")
                            st.cache_resource.clear()
                            st.rerun()
                        except json.JSONDecodeError as e:
                            st.error(f"Invalid JSON: {e}")
                        except Exception as e:
                            st.error(f"Import error: {e}")
                            import traceback
                            st.code(traceback.format_exc())
    
    with tab6:
        st.header("About Stochastic Capacity Simulator")
        
        st.markdown("""
        ### Overview
        This system simulates factory production over **360 days** using **10-minute micro-steps** 
        (51,840 steps total) to capture non-linear relationships between downtime, electronic rebooting, 
        and thermal decay.
        
        ### Key Features
        
        #### 1. Micro-Step Simulation
        - Simulates production in **10-minute intervals** (not daily averages)
        - Captures power outages, thermal recovery, and electronic reboots accurately
        - Models machine interdependencies (e.g., can't stretch if preform injector was down)
        
        #### 2. Machine State Machine
        Each machine tracks:
        - **Temperature percentage** (0.0 to 1.0) - thermal state
        - **Machine state** (RUNNING, DOWN, REBOOTING, HEATING)
        - **Electronic reboot timer** - tracks initialization delays
        - **Production statistics** - efficiency, downtime, wait times
        
        #### 3. Machine Type Profiles
        
        - **Injector**: Electronic penalty (20-60 min, configurable), Thermal penalty depends on mould (preform moulds require 4-hour warm-up)
        - **Stretcher**: No penalties, instant recovery, consumes from WIP buffer
        - **Blow Moulder**: 1-hour thermal stabilization after power cuts
        
        **Note**: Thermal behavior is per-machine (via `preheat_target_temp`, `heat_rate`, `decay_rate`), not per-mould.
        
        #### 4. Historical Bias Learning
        Uses bias slider (α) to weight historical data:
        - **α = 1.0**: Only last 30 days (captures recent improvements)
        - **α = 0.0**: Full historical average
        - **α = 0.5**: Weighted average
        
        #### 5. Monte Carlo Analysis
        Runs multiple iterations to generate:
        - Production distribution
        - 10th percentile (pessimistic) scenario
        - Success rate statistics
        - Bottleneck identification
        
        #### 6. WIP Buffer System
        - **Intermediate Components**: Components (like preforms) stored in Work-in-Progress buffers
        - **Buffer Independence**: Downstream machines (stretchers) consume from buffer regardless of upstream machine state
        - **Material Starvation**: Detected when buffers run empty, causing downstream machines to wait
        
        #### 7. Gap Analysis
        Identifies bottlenecks and recommends:
        - **WIP Buffer Increases**: If material starvation is the primary bottleneck
        - **UPS Units**: If electronic wait time is the bottleneck (prioritized when >50% of downtime)
        - **Additional Machines**: If thermal recovery is limiting
        - **Additional Moulds**: If machines run efficiently but production is insufficient
        
        **Cost-Effectiveness**: System prioritizes UPS recommendations when electronic wait dominates downtime, as UPS is cheaper than new machines.
        """)
        
        st.markdown("---")
        st.subheader("Usage Instructions")
        st.markdown("""
        1. **Configure Database**: Enter your PostgreSQL connection string in the sidebar
        2. **Initialize Schema**: Click "Initialize Schema" to create database tables
        3. **Load Data**: Click "Create Initial Data" to seed from production_flow.txt, or import your own production history
        4. **Set Parameters**: Adjust demand, days, runs, and power parameters in the sidebar
        5. **Run Simulation**: Click "Run Simulation" and wait for results
        6. **Review Results**: Check the Results and Analysis tabs for insights
        """)


if __name__ == "__main__":
    main()

