# Quick Start - Running with Streamlit

## Prerequisites

1. **PostgreSQL Database**: Make sure PostgreSQL is running and you have a database created:
   ```bash
   createdb markov_chains
   ```

2. **Python Dependencies**: Install required packages:
   ```bash
   source venv/bin/activate  # If using virtual environment
   pip install -r requirements.txt
   ```

## Running the Application

1. **Start Streamlit**:
   ```bash
   streamlit run streamlit_app.py
   ```

2. **Access the UI**: The app will open in your browser (usually at `http://localhost:8501`)

## First-Time Setup

1. **Configure Database Connection**:
   - In the sidebar, enter your PostgreSQL connection string
   - Default: `postgresql://localhost/markov_chains`
   - Click "Test Connection" to verify

2. **Initialize Database Schema**:
   - Click "🔄 Initialize/Migrate Schema" button
   - This will create all tables and migrate any existing data

3. **Seed Data (Optional)**:
   - You can seed the database from the Mermaid graph:
   ```bash
   python seed_from_mermaid.py --database-url postgresql://localhost/markov_chains
   ```

## Using the Application

### Data Management Tab
- **Machines**: Add/edit machines with new thermal model fields:
  - `preheat_target_temp` (°C) - Target operating temperature
  - `heat_rate` (°C/min) - Heating rate
  - `decay_rate` (°C/min) - Cooling rate
  - No tonnage field needed!

- **Moulds**: Add/edit moulds (no tonnage_required or is_running_preform)
- **Components**: Add components with WIP buffer settings
- **Component Processes**: Define production routes

### Simulation Tab
- Configure simulation parameters:
  - `simulation_days`: Forward horizon (e.g., 360)
  - `monte_carlo_runs`: Number of iterations (e.g., 500)
  - `alpha`: Historical bias (0.0 to 1.0)
- Set component demands
- Run simulation

### Results Tab
- View simulation results
- See gap analysis and recommendations

## Important Notes

- **IM1 and IM10**: These machines should have:
  - `preheat_target_temp = 220.0` °C
  - `heat_rate = 0.917` °C/min (4-hour cold start)
  - `decay_rate = 0.10` °C/min
  - `electronic_wait_minutes = 40.0`

- **Other Machines**: Set thermal fields to 0 (no preheat needed)

- **Machine-Mould Compatibility**: Use the seed script or manually create MachineMould relationships (no tonnage matching needed)

## Troubleshooting

- **Import errors**: Make sure virtual environment is activated
- **Database connection errors**: Check PostgreSQL is running and credentials are correct
- **Schema errors**: Run the migration/initialization again

