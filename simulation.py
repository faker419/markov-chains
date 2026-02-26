"""
Power event generation for the event-driven simulation engine.
Uses DowntimeEvent and configurable parameters (no ProductionHistory / alpha).
"""
import random
from sqlalchemy.orm import Session
from models import DowntimeEvent


class PowerEventGenerator:
    """
    Generates power events using DowntimeEvent data and configurable parameters.

    Power events are factory-wide: when a power failure occurs, all machines go down.
    """

    def __init__(self, session: Session, **overrides):
        """
        Initialize power event generator.

        Args:
            session: SQLAlchemy session
            **overrides: Optional parameters (from UI or defaults):
                probability_of_failure: per-check failure probability (default 0.01)
                default_outage_duration_minutes: when no DowntimeEvent data (default 30.0)
                outage_duration_variation_min, outage_duration_variation_max: multiplier range (default 0.5, 1.5)
                outage_duration_min_minutes: minimum outage length (default 10.0)
        """
        self.session = session
        self._overrides = overrides
        self.probability_of_failure = 0.0
        self.average_outage_duration = 0.0
        self._calculate_probabilities()

    def _calculate_probabilities(self):
        """Set failure probability and average outage duration from DowntimeEvent or overrides."""
        all_downtime_events = self.session.query(DowntimeEvent).all()
        default_dur = self._overrides.get("default_outage_duration_minutes", 30.0)
        if all_downtime_events:
            total_events = len(all_downtime_events)
            total_duration = sum(e.duration_minutes for e in all_downtime_events)
            self.average_outage_duration = total_duration / total_events if total_events > 0 else default_dur
        else:
            self.average_outage_duration = default_dur
        self.probability_of_failure = self._overrides.get("probability_of_failure", 0.01)

    def should_power_fail(self):
        """Return True if power should fail at this check."""
        return random.random() < self.probability_of_failure

    def get_outage_duration(self):
        """Return duration of power outage in minutes (with variation)."""
        base_duration = self.average_outage_duration
        vmin = self._overrides.get("outage_duration_variation_min", 0.5)
        vmax = self._overrides.get("outage_duration_variation_max", 1.5)
        variation = random.uniform(vmin, vmax)
        min_minutes = self._overrides.get("outage_duration_min_minutes", 10.0)
        return max(min_minutes, base_duration * variation)
