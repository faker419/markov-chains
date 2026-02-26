"""
Main application entry point for Stochastic Capacity Simulator.
"""
import argparse
import sys
from sqlalchemy.orm import Session
from sqlalchemy import func
from database import (
    create_database_engine, init_database, get_session, create_initial_data
)
from models import SimulationConfig, ComponentDemand
from monte_carlo import MonteCarloRunner


def main():
    """Main application entry point."""
    parser = argparse.ArgumentParser(
        description='Stochastic Capacity Simulator - Factory Production Simulation'
    )
    parser.add_argument(
        '--database-url',
        type=str,
        default='postgresql://localhost/markov_chains',
        help='PostgreSQL database connection string (e.g., postgresql://user:password@host/database)'
    )
    parser.add_argument(
        '--init-db',
        action='store_true',
        help='Initialize database schema'
    )
    parser.add_argument(
        '--create-sample-data',
        action='store_true',
        help='Create sample data for testing'
    )
    parser.add_argument(
        '--days',
        type=int,
        default=360,
        help='Number of days to simulate'
    )
    parser.add_argument(
        '--runs',
        type=int,
        default=1000,
        help='Number of Monte Carlo iterations'
    )
    parser.add_argument(
        '--config-id',
        type=int,
        help='Use existing simulation config by ID'
    )
    
    args = parser.parse_args()
    
    # Create database connection
    try:
        engine = create_database_engine(args.database_url)
    except Exception as e:
        print(f"Error creating database engine: {e}")
        sys.exit(1)
    
    # Initialize database if requested
    if args.init_db:
        print("Initializing database schema...")
        try:
            init_database(engine, args.database_url)
        except Exception as e:
            print(f"Error initializing database: {e}")
            sys.exit(1)
    
    # Create initial data if requested
    if args.create_sample_data:
        print("Creating initial factory data from Mermaid graph...")
        session = get_session(engine)
        try:
            create_initial_data(session)
        finally:
            session.close()
    
    # Get or create simulation config
    session = get_session(engine)
    try:
        if args.config_id:
            config = session.query(SimulationConfig).filter_by(id=args.config_id).first()
            if not config:
                print(f"Error: Config ID {args.config_id} not found.")
                sys.exit(1)
        else:
            # Create new config (demand is per component in ComponentDemand, not on config)
            config = SimulationConfig(
                name=f"Simulation - Days={args.days}",
                simulation_days=args.days,
                monte_carlo_runs=args.runs
            )
            session.add(config)
            session.commit()
            session.refresh(config)
            print(f"Created simulation config (ID: {config.id})")
        
        total_demand_from_config = session.query(func.coalesce(func.sum(ComponentDemand.demand), 0)).filter_by(
            config_id=config.id
        ).scalar() or 0
        
        # Run Monte Carlo simulation
        print("\n" + "="*60)
        print("STOCHASTIC CAPACITY SIMULATOR")
        print("="*60)
        print(f"Configuration:")
        print(f"  Simulation Days: {config.simulation_days}")
        print(f"  Monte Carlo Runs: {config.monte_carlo_runs}")
        print(f"  Total Demand (from component demands): {total_demand_from_config:,.0f} units")
        print("="*60 + "\n")
        
        runner = MonteCarloRunner(session, config)
        results = runner.run(save_results=True)
        
        # Print results
        print("\n" + "="*60)
        print("SIMULATION RESULTS")
        print("="*60)
        print(f"Total Runs: {results['summary']['total_runs']}")
        print(f"Runs Meeting Demand: {results['summary']['runs_meeting_demand']}")
        print(f"Success Rate: {results['summary']['success_rate']:.2f}%")
        print()
        
        analysis = results['analysis']
        print("GAP ANALYSIS")
        print("="*60)
        print(f"Status: {analysis['status']}")
        
        if 'p10_production' in analysis:
            print(f"P10 Production: {analysis['p10_production']:,.0f} units")
            print(f"Demand: {analysis['demand']:,.0f} units")
            print(f"Shortfall: {analysis.get('shortfall', 0):,.0f} units")
            print()
            print(f"Average Electronic Wait: {analysis.get('avg_electronic_wait_minutes', 0):.1f} minutes")
            print(f"Average Thermal Wait: {analysis.get('avg_thermal_wait_minutes', 0):.1f} minutes")
            print(f"Average Downtime: {analysis.get('avg_downtime_minutes', 0):.1f} minutes")
            print()
        
        if 'recommendations' in analysis and analysis['recommendations']:
            print("PURCHASE RECOMMENDATIONS")
            print("="*60)
            for i, rec in enumerate(analysis['recommendations'], 1):
                print(f"\n{i}. {rec['type']} (Priority: {rec['priority'].upper()})")
                print(f"   Reason: {rec['reason']}")
                if 'affected_machines' in rec:
                    print(f"   Affected Machines: {', '.join(rec['affected_machines'])}")
                if 'estimated_impact' in rec:
                    print(f"   Estimated Impact: {rec['estimated_impact']}")
        else:
            print("\nNo purchase recommendations - production capacity is sufficient!")
        
        print("\n" + "="*60)
        
    except Exception as e:
        session.rollback()
        print(f"Error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        session.close()


if __name__ == '__main__':
    main()

