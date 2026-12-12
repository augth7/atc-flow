"""Load the three input files and normalise them into a Scenario.

Adapted from load_airspace_graph() in ConflictDetection.ipynb, plus the
flight-plan checks that the notebook ran inside detect_conflicts().
"""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx

from atc_flow.models import (
    Aircraft,
    Edge,
    FlightPlan,
    Scenario,
    ValidationIssue,
    Waypoint,
)

AIRSPACE_FILE = "airspace.graphml"
AIRCRAFT_FILE = "aircraft.json"
FLIGHT_PLANS_FILE = "flight_plans.json"


def load_scenario(scenario_dir: str | Path) -> Scenario:
    scenario_dir = Path(scenario_dir)
    graph = nx.read_graphml(scenario_dir / AIRSPACE_FILE)

    waypoints, edges = [], []
    for node_id, data in graph.nodes(data=True):
        if "latitude" not in data or "longitude" not in data:
            raise ValueError(f"Node {node_id} missing latitude/longitude attributes")
        waypoints.append(
            Waypoint(id=node_id, latitude=data["latitude"], longitude=data["longitude"])
        )
    for source, target, data in graph.edges(data=True):
        if "distance_nm" not in data:
            raise ValueError(f"Edge {source}->{target} missing distance_nm attribute")
        edges.append(Edge(source=source, target=target, distance_nm=data["distance_nm"]))

    aircraft = [
        Aircraft(**a) for a in json.loads((scenario_dir / AIRCRAFT_FILE).read_text())
    ]
    plans = [
        FlightPlan(**p) for p in json.loads((scenario_dir / FLIGHT_PLANS_FILE).read_text())
    ]

    scenario = Scenario(
        name=scenario_dir.name,
        waypoints=waypoints,
        edges=edges,
        aircraft=aircraft,
        flight_plans=plans,
    )
    scenario.issues = validate_scenario(scenario)
    return scenario


def validate_scenario(scenario: Scenario) -> list[ValidationIssue]:
    """Consistency checks. Errors exclude a flight plan; warnings do not."""
    issues: list[ValidationIssue] = []
    nodes = {w.id for w in scenario.waypoints}
    edges = {(e.source, e.target) for e in scenario.edges}
    aircraft = scenario.aircraft_by_id()
    seen: set[str] = set()

    def err(ac: str, msg: str) -> None:
        issues.append(ValidationIssue(aircraft_id=ac, severity="error", message=msg))

    for plan in scenario.flight_plans:
        ac = plan.aircraft_id
        if ac in seen:
            err(ac, "duplicate flight plan for this aircraft")
        seen.add(ac)
        if ac not in aircraft:
            err(ac, f"unknown aircraft_id: {ac}")
        if len(plan.route) < 2:
            err(ac, "route must contain at least two waypoints")
        for node in plan.route:
            if node not in nodes:
                err(ac, f"unknown route waypoint: {node}")
        for a, b in zip(plan.route[:-1], plan.route[1:]):
            if a in nodes and b in nodes and (a, b) not in edges:
                err(ac, f"missing airspace edge: {a} -> {b}")
        if plan.cruise_altitude_ft <= 0:
            err(ac, "cruise altitude must be positive")
        if plan.departure_time_s < 0:
            issues.append(
                ValidationIssue(
                    aircraft_id=ac, severity="warning", message="negative departure time"
                )
            )
        spec = aircraft.get(ac)
        if spec and spec.max_altitude_ft and plan.cruise_altitude_ft > spec.max_altitude_ft:
            err(ac, "cruise altitude above aircraft ceiling")

    for a in scenario.aircraft:
        if a.speed_kt <= 0:
            issues.append(
                ValidationIssue(aircraft_id=a.id, severity="error", message="speed must be positive")
            )
    return issues
