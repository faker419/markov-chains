# Event-Driven Simulation Refactor - Implementation Notes

## Status
The event-driven refactor is a major undertaking that requires careful implementation. The current simulation.py uses fixed 10-minute steps which works but is less efficient.

## What Needs to Be Done

1. **Event System**: Create event classes for:
   - PowerCutStart (factory-wide)
   - PowerRestored (factory-wide)
   - RebootComplete (per-machine)
   - PreheatComplete (per-machine)
   - MachineFinishesBatch (per-machine)
   - BufferCheck (per-SBM machine)
   - MaintenanceStart/End (per-machine)
   - ChangeoverStart/End (per-machine)

2. **Event Queue**: Use heapq to maintain priority queue of events sorted by timestamp

3. **Production Calculation**: Calculate production based on elapsed time between events, not fixed steps

4. **State Transitions**: Handle all state machine transitions via events

## Current State
- All model updates completed (tonnage removed, thermal model updated)
- Machine.py updated to use temperature-based thermal model
- Database migration updated
- Streamlit forms updated
- Seed script created

## Next Steps
The event-driven refactor should be done carefully with thorough testing. The current fixed-step approach works and can be used while the event-driven version is developed and tested.

