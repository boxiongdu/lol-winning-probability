import json
from pathlib import Path


SCENARIO_PATH = (
    Path(__file__).resolve().parents[2]
    / "configs"
    / "scenarios"
    / "three_events.json"
)


def load_three_event_scenario():
    """Read the Week 9 scenario from its JSON file."""
    with SCENARIO_PATH.open(encoding="utf-8") as scenario_file:
        return json.load(scenario_file)

def next_event(scenario, completed_events):
    """Return the event that comes after the completed ones."""
    events = scenario["events"]

    if type(completed_events) is not int:
        raise ValueError("The completed event count must be an integer")

    if not 0 <= completed_events < len(events):
        raise ValueError("There is no next event for that count")

    return events[completed_events]
