"""Generate the team's own test scenarios in data/scenarios/.

Run from the project root:  python scripts/make_scenarios.py
Edge distances are great-circle distances between the waypoints, so the
timing used by the detector matches the geometry.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parents[1] / "data" / "scenarios"

# A 3x3 grid of fictional waypoints over Catalonia (lat, lon).
WAYPOINTS = {
    "NW": (41.6, 1.6), "N": (41.6, 2.1), "NE": (41.6, 2.6),
    "W": (41.3, 1.6),  "C": (41.3, 2.1), "E": (41.3, 2.6),
    "SW": (41.0, 1.6), "S": (41.0, 2.1), "SE": (41.0, 2.6),
}
LINKS = [
    ("NW", "N"), ("N", "NE"), ("W", "C"), ("C", "E"), ("SW", "S"), ("S", "SE"),
    ("NW", "W"), ("W", "SW"), ("N", "C"), ("C", "S"), ("NE", "E"), ("E", "SE"),
    ("NW", "C"), ("C", "SE"), ("NE", "C"), ("C", "SW"),
]

AIRCRAFT = [
    {"id": "IBE101", "speed_kt": 450, "min_speed_kt": 380, "max_speed_kt": 490, "max_altitude_ft": 41000},
    {"id": "VLG202", "speed_kt": 450, "min_speed_kt": 380, "max_speed_kt": 480, "max_altitude_ft": 39000},
    {"id": "RYR303", "speed_kt": 420, "min_speed_kt": 360, "max_speed_kt": 450, "max_altitude_ft": 37000},
    {"id": "AEA404", "speed_kt": 480, "min_speed_kt": 400, "max_speed_kt": 510, "max_altitude_ft": 41000},
    {"id": "DLH505", "speed_kt": 460, "min_speed_kt": 390, "max_speed_kt": 500, "max_altitude_ft": 41000},
]


def haversine_nm(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(2 * 3440.065 * math.asin(math.sqrt(h)), 2)


def write_airspace(path: Path) -> None:
    g = nx.DiGraph()
    for wp, (lat, lon) in WAYPOINTS.items():
        g.add_node(wp, latitude=lat, longitude=lon)
    for a, b in LINKS:
        d = haversine_nm(WAYPOINTS[a], WAYPOINTS[b])
        g.add_edge(a, b, distance_nm=d)
        g.add_edge(b, a, distance_nm=d)
    nx.write_graphml(g, path)


def write(name: str, plans: list[dict], aircraft: list[dict] = AIRCRAFT) -> None:
    d = ROOT / name
    d.mkdir(parents=True, exist_ok=True)
    write_airspace(d / "airspace.graphml")
    (d / "aircraft.json").write_text(json.dumps(aircraft, indent=2) + "\n")
    (d / "flight_plans.json").write_text(json.dumps(plans, indent=2) + "\n")


def plan(ac: str, route: str, dep: float, alt: float) -> dict:
    return {"aircraft_id": ac, "route": route.split(), "departure_time_s": dep, "cruise_altitude_ft": alt}


if __name__ == "__main__":
    # Two conflicts of different geometry: a crossing at C and a faster
    # aircraft overtaking on the SW-NE diagonal. DLH505 is unaffected.
    write("multi_conflict", [
        plan("IBE101", "W C E", 0, 35000),
        plan("VLG202", "N C S", 36, 35000),
        plan("RYR303", "SW C NE", 0, 33000),
        plan("AEA404", "SW C NE", 60, 33000),
        plan("DLH505", "SE S SW", 0, 37000),
    ])
    # Same traffic, vertically separated: the router must skip resolution.
    write("separated", [
        plan("IBE101", "W C E", 0, 35000),
        plan("VLG202", "N C S", 36, 36000),
        plan("RYR303", "SW C NE", 0, 33000),
        plan("AEA404", "SW C NE", 600, 33000),
        plan("DLH505", "SE S SW", 0, 37000),
    ])
    # Broken input for the Data Management Crew: unknown aircraft, a route
    # over a missing edge and an altitude above the aircraft ceiling.
    write("invalid_data", [
        plan("IBE101", "W C E", 0, 35000),
        plan("VLG202", "N C S", 36, 35000),
        plan("XXX999", "W C E", 0, 30000),
        plan("RYR303", "SW SE", 0, 33000),
        plan("DLH505", "SE S SW", 0, 43000),
    ])
    print(f"Scenarios written to {ROOT}")
