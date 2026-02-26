"""
Event system for discrete event simulation.

Events are stored in a priority queue (heapq) and processed in chronological order.
Each event has a timestamp and can trigger state changes or schedule new events.
"""
import heapq
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Any


class EventType(Enum):
    """Types of events in the simulation."""
    POWER_CUT_START = "power_cut_start"
    POWER_RESTORED = "power_restored"
    REBOOT_COMPLETE = "reboot_complete"
    PREHEAT_COMPLETE = "preheat_complete"
    MACHINE_FINISHES_BATCH = "machine_finishes_batch"
    BUFFER_CHECK = "buffer_check"
    MAINTENANCE_START = "maintenance_start"
    MAINTENANCE_END = "maintenance_end"
    CHANGEOVER_START = "changeover_start"
    CHANGEOVER_END = "changeover_end"


@dataclass
class SimulationEvent:
    """
    Base event class for discrete event simulation.
    
    Events are ordered by timestamp (earliest first).
    For events with the same timestamp, lower priority values are processed first.
    """
    timestamp: float  # Simulation time in minutes from start
    event_type: EventType
    machine_id: Optional[int] = None  # None for factory-wide events
    priority: int = 0  # Lower = higher priority (for same timestamp)
    data: dict = field(default_factory=dict)  # Additional event data
    
    def __lt__(self, other):
        """Comparison for heapq (min-heap)."""
        if self.timestamp != other.timestamp:
            return self.timestamp < other.timestamp
        return self.priority < other.priority
    
    def __repr__(self):
        machine_str = f" machine={self.machine_id}" if self.machine_id else ""
        return f"<{self.event_type.value}@{self.timestamp:.2f}min{machine_str}>"


class EventQueue:
    """
    Priority queue for simulation events using heapq.
    
    Events are processed in chronological order (earliest timestamp first).
    """
    
    def __init__(self):
        self.queue = []
        self.event_count = 0  # For tie-breaking
    
    def push(self, event: SimulationEvent):
        """Add an event to the queue."""
        # Use event_count as tie-breaker for events with same timestamp and priority
        heapq.heappush(self.queue, (event.timestamp, event.priority, self.event_count, event))
        self.event_count += 1
    
    def pop(self) -> Optional[SimulationEvent]:
        """Remove and return the earliest event."""
        if not self.queue:
            return None
        _, _, _, event = heapq.heappop(self.queue)
        return event
    
    def peek(self) -> Optional[SimulationEvent]:
        """Return the earliest event without removing it."""
        if not self.queue:
            return None
        _, _, _, event = self.queue[0]
        return event
    
    def empty(self) -> bool:
        """Check if queue is empty."""
        return len(self.queue) == 0
    
    def size(self) -> int:
        """Get number of events in queue."""
        return len(self.queue)

