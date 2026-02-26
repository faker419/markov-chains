"""
Inspect the last simulation run from the database to diagnose issues.

Usage:
  python inspect_last_run.py [--database-url URL]

Prints the most recent SimulationConfig and its SimulationResult rows:
  - Demand vs production (P10/P50/P90), success rate
  - Average material starvation, electronic wait, thermal wait, downtime
  - Sample of runs (first 5) with production and demand_met
"""
import argparse
import sys

from database import create_database_engine, get_session
from models import SimulationConfig, SimulationResult, ComponentDemand


def main():
    parser = argparse.ArgumentParser(description="Inspect last simulation run")
    parser.add_argument(
        "--database-url",
        type=str,
        default="postgresql://localhost/markov_chains",
        help="PostgreSQL connection string",
    )
    args = parser.parse_args()

    try:
        engine = create_database_engine(args.database_url)
    except Exception as e:
        print(f"Error connecting to database: {e}", file=sys.stderr)
        sys.exit(1)

    session = get_session(engine)

    # Last config by created_at
    config = session.query(SimulationConfig).order_by(
        SimulationConfig.created_at.desc()
    ).first()

    if not config:
        print("No simulation config found in database.")
        session.close()
        sys.exit(0)

    # Demand for this config (sum over components)
    demands = session.query(ComponentDemand).filter_by(config_id=config.id).all()
    total_demand = sum(d.demand for d in demands)

    # All result rows for this config
    results = (
        session.query(SimulationResult)
        .filter_by(config_id=config.id)
        .order_by(SimulationResult.run_number)
        .all()
    )

    session.close()

    # Summary
    print("=" * 60)
    print("LAST SIMULATION RUN")
    print("=" * 60)
    print(f"Config: {config.name} (id={config.id})")
    print(f"Created: {config.created_at}")
    print(f"Simulation days: {config.simulation_days}")
    print(f"Monte Carlo runs: {config.monte_carlo_runs}")
    print(f"Total demand: {total_demand:,.0f}")
    print(f"Result rows: {len(results)}")
    print()

    if not results:
        print("No result rows saved for this config (run may not have saved_results=True).")
        sys.exit(0)

    productions = [r.total_production for r in results]
    demand_met_count = sum(1 for r in results if r.demand_met)
    success_rate = 100.0 * demand_met_count / len(results)

    def pct(x, p):
        if not x:
            return 0.0
        idx = max(0, int(len(x) * p / 100.0) - 1)
        return sorted(x)[idx]

    print("Production vs demand")
    print("-" * 40)
    print(f"  P10 production: {pct(productions, 10):,.0f}")
    print(f"  P50 production: {pct(productions, 50):,.0f}")
    print(f"  P90 production: {pct(productions, 90):,.0f}")
    print(f"  Demand:         {total_demand:,.0f}")
    print(f"  Success rate:   {success_rate:.1f}% ({demand_met_count}/{len(results)} runs met demand)")
    print()

    # Averages for diagnosis
    avg_prod = sum(productions) / len(productions)
    avg_downtime = sum(r.total_downtime_minutes for r in results) / len(results)
    avg_electronic = sum(r.electronic_wait_minutes for r in results) / len(results)
    avg_thermal = sum(r.thermal_wait_minutes for r in results) / len(results)
    avg_material = sum(r.material_starvation_minutes for r in results) / len(results)

    print("Averages across runs (diagnostics)")
    print("-" * 40)
    print(f"  Avg production:              {avg_prod:,.0f}")
    print(f"  Avg total downtime (min):    {avg_downtime:,.0f}")
    print(f"  Avg electronic wait (min):  {avg_electronic:,.0f}")
    print(f"  Avg thermal wait (min):     {avg_thermal:,.0f}")
    print(f"  Avg material starvation:    {avg_material:,.0f}")
    if avg_downtime > 0:
        print("  (High material starvation → stretcher waiting for preforms; check injector capacity / initial_stock)")
    print()

    print("Sample of runs (first 5)")
    print("-" * 40)
    for r in results[:5]:
        shortfall = max(0, total_demand - r.total_production)
        print(f"  Run {r.run_number}: production={r.total_production:,.0f}  demand_met={r.demand_met}  shortfall={shortfall:,.0f}  material_starvation={r.material_starvation_minutes:,.0f} min")
    print("=" * 60)


if __name__ == "__main__":
    main()
