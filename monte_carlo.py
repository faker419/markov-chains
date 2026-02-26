"""
Monte Carlo simulation runner.
"""
import time
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from models import SimulationConfig, SimulationResult
from simulation_event_driven import EventDrivenSimulation
from analyzer import PurchaseAnalyzer


class MonteCarloRunner:
    """
    Runs multiple simulation iterations and aggregates results.
    """
    
    def __init__(
        self,
        session: Session,
        config: SimulationConfig,
        warm_start: bool = True,
        power_params: dict = None,
    ):
        """
        Initialize Monte Carlo runner.

        Args:
            session: SQLAlchemy session
            config: SimulationConfig object
            warm_start: If True, machines start at preheat_target_temp; False = cold start at 0°C
            power_params: Optional overrides for power/stochastic params (see PowerEventGenerator)
        """
        self.session = session
        self.config = config
        self.simulation = EventDrivenSimulation(session, config, warm_start=warm_start, power_params=power_params)
        
        self.analyzer = PurchaseAnalyzer(session)
    
    def run(
        self,
        save_results: bool = True,
        progress_callback=None,
    ) -> Dict[str, Any]:
        """
        Run Monte Carlo simulation.

        Args:
            save_results: Whether to save results to database
            progress_callback: Optional callable(run_num, total, elapsed_sec) called at progress points (e.g. for UI progress bar)

        Returns:
            dict: Aggregated results and analysis
        """
        results = []
        total = self.config.monte_carlo_runs
        # Progress interval: every 5/10/25/50/100 depending on total
        if total <= 50:
            progress_every = 5
        elif total <= 200:
            progress_every = 10
        elif total <= 500:
            progress_every = 25
        elif total <= 1000:
            progress_every = 50
        else:
            progress_every = 100

        print(f"Running {total} Monte Carlo iterations (progress every {progress_every} runs)...")
        start_time = time.time()

        for run_num in range(1, total + 1):
            # Run single simulation
            result = self.simulation.run()
            results.append(result)

            elapsed = time.time() - start_time
            # Progress print and callback
            if run_num == 1 or run_num % progress_every == 0 or run_num == total:
                rate = run_num / elapsed if elapsed > 0 else 0
                eta = (total - run_num) / rate if rate > 0 else 0
                print(f"  Run {run_num}/{total} done  (elapsed {elapsed:.1f}s, ~{eta:.0f}s remaining)")
                if progress_callback:
                    progress_callback(run_num, total, elapsed)
            
            # Save to database if requested
            if save_results:
                sim_result = SimulationResult(
                    config_id=self.config.id,
                    run_number=run_num,
                    total_production=result['total_production'],
                    total_downtime_minutes=result['total_downtime_minutes'],
                    electronic_wait_minutes=result['total_electronic_wait_minutes'],
                    thermal_wait_minutes=result['total_thermal_wait_minutes'],
                    material_starvation_minutes=result.get('total_material_starvation_minutes', 0.0),
                    demand_met=result['demand_met']
                )
                self.session.add(sim_result)
        
        if save_results:
            self.session.commit()
        
        print("Monte Carlo simulation complete. Analyzing results...")
        
        # Perform gap analysis
        analysis = self.analyzer.analyze_purchases(results, percentile=10.0)
        
        return {
            'simulation_results': results,
            'analysis': analysis,
            'summary': {
                'total_runs': len(results),
                'runs_meeting_demand': sum(1 for r in results if r['demand_met']),
                'success_rate': sum(1 for r in results if r['demand_met']) / len(results) * 100.0
            }
        }

