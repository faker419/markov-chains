# Stochastic Capacity Simulator

A sophisticated factory production simulation system that models the "messy reality" of manufacturing operations. Unlike standard spreadsheets that assume 100% capacity, this system uses historical production data to predict whether you can meet demand over a configurable production horizon (e.g. 360 days), accounting for:

- Power outages and recovery times
- Machine thermal debt (warm-up requirements)
- Electronic reboot delays
- Machine interdependencies
- Monte Carlo uncertainty analysis

## Core Features

### 1. Simulation Engine
- **Event-driven**: Time advances to the next event (power checks every 10 min, power restore, reboot complete, etc.). Horizon = Simulation Days × 24 × 60 minutes. Captures non-linear relationships between downtime, electronic rebooting, and thermal decay.

### 2. Machine State Machine
Each machine tracks:
- **Temperature in °C** - current_temp, preheat_target_temp; heat_rate and decay_rate in °C/min
- **Machine state** (RUNNING, DOWN, REBOOTING, HEATING, IDLE_WAITING_FOR_MATERIAL)
- **Electronic reboot timer** - tracks initialization delays
- **Production statistics** - efficiency, downtime, wait times

### 3. Machine Type Profiles

#### Preform Injector
- **Electronic Penalty**: 20-60 minute wait after power returns (skipped if UPS present)
- **Thermal Penalty**: 4-hour warm-up from cold start (25% per hour recovery rate)
- **Output**: Preforms that MUST go through stretching

#### Direct Injector
- **Electronic Penalty**: 20-60 minute wait (skipped if UPS present)
- **Thermal Penalty**: None
- **Output**: Direct components (e.g., caps) that don't require stretching

#### Stretcher
- **Electronic Penalty**: None
- **Thermal Penalty**: None (instant recovery)
- **Process**: Converts preforms into finished bottles

#### Blow Moulder
- **Electronic Penalty**: None
- **Thermal Penalty**: Fixed 1-hour stabilization after any power cut

### 4. Power and downtime
Power failure probability and outage duration are set in the UI (Power & stochastic parameters). When **DowntimeEvent** rows exist, average outage duration is taken from that data; otherwise defaults apply. There is no ProductionHistory or alpha; the power model uses DowntimeEvent and the configurable parameters only.

### 5. Monte Carlo Analysis
Runs 1,000 simulation iterations to generate:
- Production distribution
- 10th percentile (pessimistic) scenario
- Success rate statistics
- Bottleneck identification

### 6. Gap Analysis & Purchase Recommendations
After simulation, the system identifies bottlenecks and recommends:

- **UPS Units**: If electronic wait time is the primary bottleneck
- **Additional Machines**: If thermal recovery is limiting production
- **Additional Moulds**: If machines run efficiently (>90%) but production is insufficient (physical bottleneck)

## Installation

### Prerequisites
- Python 3.8+
- PostgreSQL database

### Setup

1. Clone the repository:
```bash
git clone <repository-url>
cd markov-chains
```

2. Create a virtual environment (recommended):
```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Set up PostgreSQL database:
```bash
# Create the database
createdb markov_chains

# Or use the setup script
./setup_db.sh
```

5. Initialize database schema:
```bash
python main.py --init-db
```

6. Create sample data (optional):
```bash
python main.py --create-sample-data
```

## Usage

### Web Interface (Recommended)

Launch the Streamlit web interface:
```bash
# Activate virtual environment first
source venv/bin/activate

# Install Streamlit dependencies (if not already installed)
pip install -r requirements.txt

# Launch web interface
streamlit run streamlit_app.py
```

The web interface will open in your browser at `http://localhost:8501`

### Command Line Interface

Run a simulation with default parameters:
```bash
# Activate virtual environment first
source venv/bin/activate

python main.py
```

### Custom Parameters

```bash
python main.py --config-id 1 --days 360 --runs 1000
```

Demand is set **per component** in the database (via the web UI or ComponentDemand table). Use `--config-id` to run with an existing config that already has component demands.

### Parameters

- `--days`: Number of days to simulate (default: 360)
- `--runs`: Number of Monte Carlo iterations (default: 1,000)
- `--database-url`: PostgreSQL connection string (default: postgresql://localhost/markov_chains)
- `--init-db`: Initialize database schema
- `--create-sample-data`: Create sample data for testing
- `--config-id`: Use existing simulation config by ID (config must have ComponentDemand rows for demand)

## Architecture

### Database Schema

- **machines**: Machine specifications (cycle time, electronic wait, thermal model in °C)
- **moulds**: Mould compatibility and cavitation (parallelism)
- **component_processes**: Process flows (DIRECT_BLOW, DIRECT_INJECTION, INJECTION_STRETCH) and mould links
- **component_demands**: Per-component demand quantities per simulation config
- **downtime_events**: Historical downtime for power model (average outage duration); failure probability from UI
- **simulation_config**: Simulation configuration (simulation_days, monte_carlo_runs)
- **simulation_results**: Results from Monte Carlo runs

### Key Components

1. **models.py**: SQLAlchemy database models
2. **machine.py**: Machine class with state machine and thermal tracking
3. **simulation.py**: 10-minute micro-step simulation engine
4. **monte_carlo.py**: Monte Carlo runner for multiple iterations
5. **analyzer.py**: Gap analysis and purchase recommendations
6. **database.py**: Database utilities and sample data generation
7. **main.py**: Application entry point

## How It Works

### Phase 1: Knowledge Extraction
The system reads the PostgreSQL database to understand:
- Component process flows (which moulds produce which components; injection/stretch/blow)
- Machine specifications and capabilities
- Mould compatibility and cavitation

### Phase 2: Learning the "Friction"
Using the historical bias slider (α), the system calculates:
- Probability of power failure per 10-minute step
- Average duration of power outages
- Weighted historical patterns

### Phase 3: Simulation Over the Horizon
Over the configured simulation days:
1. Check if power event occurs (probability per check; factory-wide)
2. Update machine states (DOWN → REBOOTING → HEATING → RUNNING)
3. Track thermal recovery (temperature in °C; heat_rate and decay_rate)
4. Track electronic reboot timers
5. Calculate production based on machine state and mould cavitation
6. Handle WIP buffers (stretchers consume preforms; injectors/blow produce)

### Phase 4: Gap Analysis
After 1,000 Monte Carlo runs:
1. Calculate 10th percentile production (pessimistic scenario)
2. Compare against demand
3. Identify bottlenecks:
   - Electronic wait time → Recommend UPS
   - Thermal wait time → Recommend Additional Machine
   - High efficiency but low production → Recommend Additional Moulds

## Troubleshooting

### PostgreSQL Connection Issues

1. **Check PostgreSQL is running:**
   ```bash
   pg_isready -h localhost
   ```

2. **Create database if it doesn't exist:**
   ```bash
   createdb markov_chains
   ```

3. **Test connection:**
   ```bash
   psql -d markov_chains -c "SELECT 1;"
   ```

4. **Check connection string format:**
   - Local default: `postgresql://localhost/markov_chains`
   - With user: `postgresql://username@localhost/markov_chains`
   - With password: `postgresql://username:password@localhost/markov_chains`

### Python Package Issues

If you get import errors, make sure you:
1. Created and activated the virtual environment
2. Installed all requirements: `pip install -r requirements.txt`

## Example Output

```
================================================================
STOCHASTIC CAPACITY SIMULATOR
================================================================
Configuration:
  Alpha (Historical Bias): 0.5
  Simulation Days: 360
  Monte Carlo Runs: 1000
  Total Demand (from component demands): 3,600,000 units
================================================================

Running 1000 Monte Carlo iterations...
  Completed 100/1000 runs...
  Completed 200/1000 runs...
  ...
Monte Carlo simulation complete. Analyzing results...

================================================================
SIMULATION RESULTS
================================================================
Total Runs: 1000
Runs Meeting Demand: 342
Success Rate: 34.20%

GAP ANALYSIS
================================================================
Status: bottleneck_identified
P10 Production: 3,456,000 units
Demand: 3,600,000 units
Shortfall: 144,000 units

Average Electronic Wait: 1,250.5 minutes
Average Thermal Wait: 890.3 minutes
Average Downtime: 2,140.8 minutes

PURCHASE RECOMMENDATIONS
================================================================

1. UPS (Priority: HIGH)
   Reason: Electronic wait time is 1250.5 minutes. 2 injector(s) without UPS protection.
   Affected Machines: preform_injector, direct_injector
   Estimated Impact: Could reduce downtime by 1250.5 minutes per run
```

## Troubleshooting

### Simulation shows 0 production for stretch components

If **Total Production** and **Machine Performance** are zero (or only some machines show production), the most common cause is **missing ComponentProcess** rows for the demanded components. The simulation needs a process flow (injection mould → preform → stretch mould → bottle) to assign moulds and credit production.

1. **Check the last run and trace the setup:**
   ```bash
   ./venv/bin/python inspect_last_run.py
   ./venv/bin/python trace_simulation.py --config-id <id>
   ```
   If the trace shows `[NO ComponentProcess]` for your demanded components, process flows are missing.

2. **Create missing process flows** (for stretch bottles with names like "X from 13.5g"):
   ```bash
   ./venv/bin/python create_missing_process_flows.py
   ```
   This creates INJECTION_STRETCH process flows for final components that have "from Xg" in the name and a matching preform. Re-run the simulation afterward.

3. **New databases:** The seed (`seed_from_mermaid.py`) now creates ComponentProcess for stretch bottles when run. If you seeded before that change, run `create_missing_process_flows.py` once.

## Contributing

Contributions are welcome! Please ensure:
- Code follows PEP 8 style guidelines
- All tests pass
- Documentation is updated

## License

[Specify your license here]
