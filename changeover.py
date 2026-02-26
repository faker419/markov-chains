"""
Mould changeover duration calculation.

Changeover duration depends on the runner types of the outgoing and incoming moulds,
and whether the changeover window overlaps with the lunch break period (13:00-14:30).
"""
from datetime import datetime, timedelta
from models import Mould


def changeover_duration(from_mould: Mould, to_mould: Mould, start_time_minutes: float) -> int:
    """
    Calculate changeover duration in minutes based on runner types and break overlap.
    
    Args:
        from_mould: The mould being removed
        to_mould: The mould being installed
        start_time_minutes: When the changeover starts (simulation time in minutes from start)
    
    Returns:
        Duration in minutes
    
    Changeover durations:
    - Hot Runner → Hot Runner: 6.5 hours (390 minutes)
    - Hot Runner → Cold Runner: 6.0 hours (360 minutes)
    - Cold Runner → Hot Runner: 6.0 hours (360 minutes)
    - Cold Runner → Cold Runner: 5.0 hours (300 minutes)
    
    Break penalty:
    - If changeover overlaps 13:00-14:30, add 1.5 hours (90 minutes)
    """
    # Base duration by runner type combination
    from_hot = from_mould.is_hot_runner if from_mould else False
    to_hot = to_mould.is_hot_runner if to_mould else False
    
    if from_hot and to_hot:
        base_minutes = 390  # 6.5 hours - both hot runner
    elif from_hot or to_hot:
        base_minutes = 360  # 6.0 hours - one hot, one cold
    else:
        base_minutes = 300  # 5.0 hours - both cold (or EBM/SBM)
    
    # Break-time penalty: does the window overlap 13:00–14:30?
    # Convert simulation time (minutes from start) to datetime for break check
    # Use a base datetime and calculate the actual time of day
    base_datetime = datetime(2024, 1, 1, 0, 0, 0)
    start_datetime = base_datetime + timedelta(minutes=start_time_minutes)
    end_datetime = start_datetime + timedelta(minutes=base_minutes)
    
    # Create break period boundaries for the same day
    break_start = start_datetime.replace(hour=13, minute=0, second=0, microsecond=0)
    break_end = start_datetime.replace(hour=14, minute=30, second=0, microsecond=0)
    
    # Check for overlap: changeover overlaps break if start < break_end AND end > break_start
    if start_datetime < break_end and end_datetime > break_start:
        base_minutes += 90  # add 1.5 hours
    
    return base_minutes


def get_changeover_description(from_mould: Mould, to_mould: Mould) -> str:
    """
    Get a human-readable description of the changeover type.
    
    Args:
        from_mould: The mould being removed
        to_mould: The mould being installed
    
    Returns:
        Description string
    """
    from_hot = from_mould.is_hot_runner if from_mould else False
    to_hot = to_mould.is_hot_runner if to_mould else False
    
    if from_hot and to_hot:
        return "Hot Runner → Hot Runner (6.5 hours base)"
    elif from_hot:
        return "Hot Runner → Cold Runner (6.0 hours base)"
    elif to_hot:
        return "Cold Runner → Hot Runner (6.0 hours base)"
    else:
        return "Cold Runner → Cold Runner (5.0 hours base)"

