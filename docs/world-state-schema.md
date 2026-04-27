# Crisis Response Swarm - World State Schema (V1 Minimal)

This is the minimum world state contract for early round-loop development.
Do not add full production fields yet. Expand only when the next slice needs them.
Agent reasoning should not mutate this schema directly; all model outputs must be validated and then applied through deterministic state update code.

## Goals Of V1

- Track simulation identity and round progression.
- Track coarse scenario urgency.
- Support minimal event feed rendering.
- Keep backend writes simple and stable.

## V1 WorldState Object

```json
{
  "simulation_id": "sim-123",
  "round": 1,
  "scenario": "Category 4 hurricane approaching Miami with landfall in 4 hours.",
  "scenario_type": "hurricane",
  "city": "Miami",
  "time_remaining_hours": 4,
  "danger_level": 3,
  "simulation_status": "running",
  "resources": {
    "ambulances_total": 10,
    "ambulances_available": 8,
    "ambulances_blocked": 0
  },
  "casualties": 0,
  "unreachable_civilians": []
}
```

## Field Definitions

- `simulation_id` (string): unique simulation identifier.
- `round` (number): current round number (starts at `0` or `1`, choose one and keep consistent).
- `scenario` (string): cleaned scenario description.
- `scenario_type` (string): one of your supported scenario types (`hurricane`, `earthquake`, etc.).
- `city` (string): primary city for the simulation.
- `time_remaining_hours` (number): time pressure countdown.
- `danger_level` (number): coarse global danger indicator for early UI.
- `simulation_status` (string): `running | paused | complete`.
- `resources` (object): minimal resource counters needed by first dashboard/event checks.
- `casualties` (number): total casualties so far.
- `unreachable_civilians` (array<string>): agent IDs currently unreachable.

## Validation Rules (V1)

- `danger_level` must be between `0` and `10`.
- `time_remaining_hours` must be `>= 0`.
- `round` must be `>= 0`.
- `casualties` must be `>= 0`.
- `resources.ambulances_available` must be `<= resources.ambulances_total`.

## Expansion Plan (Later Slices)

Add these sections only when actively implementing their logic:

1. `roads` and `road_network`
2. `shelters`, `hospitals`, `fire_stations`, `police_stations`
3. `zones`, `telecom`, `power_grid`, `threat_vector`
4. `active_journeys`, `active_dialogues`
5. `witness_events`, `broadcasts`, `direct_messages`, `resource_requests`, `cascade_events`

When expanding, preserve backward compatibility where possible and bump schema version if needed.
