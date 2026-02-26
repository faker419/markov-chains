"""
Gap analysis and purchase recommendation logic.
"""
import numpy as np
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from models import Machine, MachineType


class PurchaseAnalyzer:
    """
    Analyzes simulation results to identify bottlenecks and recommend purchases.
    """
    
    def __init__(self, session: Session):
        self.session = session
    
    def analyze_purchases(self, simulation_results: List[Dict[str, Any]], 
                         percentile: float = 10.0) -> Dict[str, Any]:
        """
        Analyze simulation results and provide purchase recommendations.
        
        Args:
            simulation_results: List of simulation result dictionaries
            percentile: Percentile to use for pessimistic analysis (default 10th)
        
        Returns:
            dict: Analysis with recommendations
        """
        if not simulation_results:
            return {
                'status': 'error',
                'message': 'No simulation results provided'
            }
        
        # Extract key metrics
        total_productions = [r['total_production'] for r in simulation_results]
        total_demands = [r['total_demand'] for r in simulation_results]
        demand_met_flags = [r['demand_met'] for r in simulation_results]
        
        electronic_waits = [r['total_electronic_wait_minutes'] for r in simulation_results]
        thermal_waits = [r['total_thermal_wait_minutes'] for r in simulation_results]
        material_starvations = [r.get('total_material_starvation_minutes', 0.0) for r in simulation_results]
        downtimes = [r['total_downtime_minutes'] for r in simulation_results]
        
        # Calculate percentiles
        production_p10 = np.percentile(total_productions, percentile)
        demand = total_demands[0] if total_demands else 0.0
        
        # Check if pessimistic scenario fails
        fails_demand = production_p10 < demand
        
        if not fails_demand:
            return {
                'status': 'success',
                'message': 'Production capacity is sufficient',
                'p10_production': production_p10,
                'demand': demand,
                'recommendations': []
            }
        
        # Identify bottlenecks
        avg_electronic_wait = np.mean(electronic_waits)
        avg_thermal_wait = np.mean(thermal_waits)
        avg_material_starvation = np.mean(material_starvations)
        avg_downtime = np.mean(downtimes)
        
        # Analyze machine statistics
        machine_stats_list = [r['machine_statistics'] for r in simulation_results]
        
        # Aggregate machine statistics across all runs
        aggregated_machine_stats = {}
        for machine_id in machine_stats_list[0].keys():
            aggregated_machine_stats[machine_id] = {
                'efficiency_pct': np.mean([
                    stats[machine_id]['efficiency_pct'] 
                    for stats in machine_stats_list
                ]),
                'electronic_wait': np.mean([
                    stats[machine_id]['total_electronic_wait_minutes']
                    for stats in machine_stats_list
                ]),
                'thermal_wait': np.mean([
                    stats[machine_id]['total_thermal_wait_minutes']
                    for stats in machine_stats_list
                ]),
                'machine_type': machine_stats_list[0][machine_id]['machine_type']
            }
        
        recommendations = []
        
        # 1. Material Starvation Bottleneck Analysis (WIP Buffer)
        if avg_material_starvation > avg_electronic_wait and avg_material_starvation > avg_thermal_wait:
            recommendations.append({
                'type': 'WIP_BUFFER',
                'priority': 'high',
                'reason': f'Material starvation time is {avg_material_starvation:.1f} minutes. '
                         f'WIP buffers are running empty, causing stretchers to wait for components.',
                'estimated_impact': 'Increase initial_stock for intermediate components or add more producer machines'
            })
        
        # 2. Electronic Bottleneck Analysis
        # Note: Electronic wait time can be reduced by setting electronic_wait_minutes to 0
        # This eliminates the reboot delay when power returns
        total_downtime = avg_electronic_wait + avg_thermal_wait + avg_material_starvation
        electronic_wait_ratio = avg_electronic_wait / total_downtime if total_downtime > 0 else 0.0
        
        # If electronic wait is significant, recommend reducing electronic_wait_minutes
        if avg_electronic_wait > 0 and (electronic_wait_ratio > 0.5 or avg_electronic_wait > avg_thermal_wait):
            # Check which machines are affected
            injector_electronic_wait = 0.0
            affected_machines = []
            for machine_id, stats in aggregated_machine_stats.items():
                if stats['machine_type'] == 'injector' and stats['electronic_wait'] > 0:
                    injector_electronic_wait += stats['electronic_wait']
                    # Find machine name
                    machine_db = self.session.query(Machine).filter_by(id=machine_id).first()
                    if machine_db and machine_db.electronic_wait_minutes > 0:
                        affected_machines.append(machine_db.name)
            
            if affected_machines:
                priority = 'high' if electronic_wait_ratio > 0.5 else 'medium'
                recommendations.append({
                    'type': 'Reduce Electronic Wait',
                    'priority': priority,
                    'reason': f'Electronic wait time is {avg_electronic_wait:.1f} minutes ({electronic_wait_ratio*100:.1f}% of total downtime). '
                             f'Consider reducing electronic_wait_minutes to 0 for machines that can auto-start when power returns.',
                    'affected_machines': affected_machines,
                    'estimated_impact': f'Could reduce downtime by {avg_electronic_wait:.1f} minutes per run by eliminating reboot delay',
                    'cost_effectiveness': f'Electronic wait represents {electronic_wait_ratio*100:.1f}% of downtime - reducing wait time is cost-effective'
                })
        
        # 3. Thermal Bottleneck Analysis
        if avg_thermal_wait > avg_electronic_wait and avg_thermal_wait > avg_material_starvation and avg_thermal_wait > 0:
            # Check if thermal wait is significant (more than 1 hour per day on average)
            thermal_wait_per_day = avg_thermal_wait / 360.0
            if thermal_wait_per_day > 60.0:  # More than 1 hour per day
                # Check which machines are affected (IM1 and IM10 have preheat_target_temp > 0)
                preform_machines = [
                    (machine_id, stats) 
                    for machine_id, stats in aggregated_machine_stats.items()
                    if stats['machine_type'] == 'injector' and stats['thermal_wait'] > 0
                ]
                
                if preform_machines:
                    recommendations.append({
                        'type': 'MACHINE',
                        'priority': 'medium',
                        'reason': f'Thermal wait time is {avg_thermal_wait:.1f} minutes. '
                                 f'Preform injectors require 4-hour warm-up after power cuts.',
                        'affected_machines': [
                            aggregated_machine_stats[mid]['machine_type'] 
                            for mid, _ in preform_machines
                        ],
                        'estimated_impact': f'Additional machine could reduce thermal bottleneck by ~50%'
                    })
        
        # 4. Physical Bottleneck Analysis (High efficiency but low production)
        high_efficiency_machines = [
            (machine_id, stats) 
            for machine_id, stats in aggregated_machine_stats.items()
            if stats['efficiency_pct'] > 90.0
        ]
        
        if high_efficiency_machines:
            # Machines are running efficiently but production is still low
            # This suggests we need more parallelism (moulds)
            recommendations.append({
                'type': 'MOULD',
                'priority': 'medium',
                'reason': f'Machines are running at >90% efficiency but production is insufficient. '
                         f'Additional moulds (cavitation) could increase parallel production.',
                'affected_machines': [
                    aggregated_machine_stats[mid]['machine_type'] 
                    for mid, _ in high_efficiency_machines
                ],
                'estimated_impact': 'Each additional cavity increases production proportionally'
            })
        
        # 4. General capacity analysis
        if not recommendations:
            # If no specific bottleneck identified, recommend capacity increase
            production_shortfall = demand - production_p10
            production_shortfall_pct = (production_shortfall / demand) * 100.0
            
            recommendations.append({
                'type': 'CAPACITY',
                'priority': 'low',
                'reason': f'Production shortfall of {production_shortfall:.0f} units '
                         f'({production_shortfall_pct:.1f}% below demand)',
                'estimated_impact': 'Consider adding production capacity'
            })
        
        return {
            'status': 'bottleneck_identified',
            'p10_production': production_p10,
            'demand': demand,
            'shortfall': demand - production_p10,
            'avg_electronic_wait_minutes': avg_electronic_wait,
            'avg_thermal_wait_minutes': avg_thermal_wait,
            'avg_material_starvation_minutes': avg_material_starvation,
            'avg_downtime_minutes': avg_downtime,
            'recommendations': recommendations,
            'machine_analysis': aggregated_machine_stats
        }

