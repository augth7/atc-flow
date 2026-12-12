"""Trajectory-based conflict detection.

Ported from detect_conflicts() in ConflictDetection.ipynb, with three changes:
  1. Separation is breached only when distances are strictly BELOW the
     minima, so a 1,000 ft altitude change counts as a valid resolution.
  2. A flight plan may override the aircraft speed (speed manoeuvres).
  3. Hits on consecutive segment pairs that belong to one continuous loss of
     separation are merged into a single conflict, keeping the closest point.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

from atc_flow.models import (
    LATERAL_MIN_NM,
    VERTICAL_MIN_FT,
    Conflict,
    FlightPlan,
    Scenario,
)


@dataclass
class TrajectoryPoint:
    node_id: str
    time_s: float
    x_nm: float
    y_nm: float
    altitude_ft: float


def _projection_origin(scenario: Scenario) -> tuple[float, float]:
    lats = [w.latitude for w in scenario.waypoints]
    lons = [w.longitude for w in scenario.waypoints]
    return sum(lats) / len(lats), sum(lons) / len(lons)


def build_trajectory(plan: FlightPlan, scenario: Scenario) -> list[TrajectoryPoint]:
    """Constant speed and altitude, straight segments, equirectangular projection."""
    speed = plan.speed_kt or scenario.aircraft_by_id()[plan.aircraft_id].speed_kt
    lat0, lon0 = _projection_origin(scenario)
    nodes = {w.id: w for w in scenario.waypoints}
    dist = {(e.source, e.target): e.distance_nm for e in scenario.edges}

    points, t = [], plan.departure_time_s
    for i, node_id in enumerate(plan.route):
        w = nodes[node_id]
        points.append(
            TrajectoryPoint(
                node_id=node_id,
                time_s=t,
                x_nm=(w.longitude - lon0) * 60.0 * math.cos(math.radians(lat0)),
                y_nm=(w.latitude - lat0) * 60.0,
                altitude_ft=plan.cruise_altitude_ft,
            )
        )
        if i < len(plan.route) - 1:
            t += dist[(node_id, plan.route[i + 1])] / speed * 3600.0
    return points


def _position_at(p0: TrajectoryPoint, p1: TrajectoryPoint, t: float):
    span = p1.time_s - p0.time_s
    r = 0.0 if abs(span) < 1e-9 else (t - p0.time_s) / span
    return (
        p0.x_nm + r * (p1.x_nm - p0.x_nm),
        p0.y_nm + r * (p1.y_nm - p0.y_nm),
        p0.altitude_ft + r * (p1.altitude_ft - p0.altitude_ft),
    )


def _closest_approach(a0, a1, b0, b1, t0, t1):
    """(time, horizontal_nm, vertical_ft) of minimum horizontal distance in [t0, t1]."""
    ax0, ay0, _ = _position_at(a0, a1, t0)
    bx0, by0, _ = _position_at(b0, b1, t0)
    ax1, ay1, _ = _position_at(a0, a1, t1)
    bx1, by1, _ = _position_at(b0, b1, t1)
    rx0, ry0 = ax0 - bx0, ay0 - by0
    vx, vy = (ax1 - bx1) - rx0, (ay1 - by1) - ry0

    candidates = [t0, t1]
    denom = vx * vx + vy * vy
    if denom > 1e-12:
        u = -(rx0 * vx + ry0 * vy) / denom
        if 0.0 <= u <= 1.0:
            candidates.append(t0 + u * (t1 - t0))

    best = (t0, math.inf, math.inf)
    for t in candidates:
        ax, ay, aa = _position_at(a0, a1, t)
        bx, by, ba = _position_at(b0, b1, t)
        h = math.hypot(ax - bx, ay - by)
        if h < best[1]:
            best = (t, h, abs(aa - ba))
    return best


def _separation_at(traj_a, traj_b, t: float) -> tuple[float, float] | None:
    """Separation at time t, or None if either aircraft is not airborne."""
    pos = []
    for traj in (traj_a, traj_b):
        for p0, p1 in zip(traj[:-1], traj[1:]):
            if p0.time_s <= t <= p1.time_s:
                pos.append(_position_at(p0, p1, t))
                break
        else:
            return None
    (ax, ay, aa), (bx, by, ba) = pos
    return math.hypot(ax - bx, ay - by), abs(aa - ba)


def _is_breach(h: float, v: float, lateral: float, vertical: float) -> bool:
    return h < lateral and v < vertical


def detect_conflicts(
    scenario: Scenario,
    flight_plans: list[FlightPlan] | None = None,
    lateral_min_nm: float = LATERAL_MIN_NM,
    vertical_min_ft: float = VERTICAL_MIN_FT,
) -> list[Conflict]:
    plans = flight_plans if flight_plans is not None else scenario.valid_flight_plans()
    trajectories = {p.aircraft_id: build_trajectory(p, scenario) for p in plans}

    conflicts: list[Conflict] = []
    for ac1, ac2 in combinations(sorted(trajectories), 2):
        t1, t2 = trajectories[ac1], trajectories[ac2]
        hits = []
        for a0, a1 in zip(t1[:-1], t1[1:]):
            for b0, b1 in zip(t2[:-1], t2[1:]):
                start, end = max(a0.time_s, b0.time_s), min(a1.time_s, b1.time_s)
                if start > end:
                    continue
                t, h, v = _closest_approach(a0, a1, b0, b1, start, end)
                if _is_breach(h, v, lateral_min_nm, vertical_min_ft):
                    hits.append((t, h, v, [a0.node_id, a1.node_id], [b0.node_id, b1.node_id]))

        # Merge hits that are one continuous event: separation never recovers
        # between them (checked at the midpoint).
        hits.sort(key=lambda x: x[0])
        events: list[list] = []
        for hit in hits:
            if events:
                prev = events[-1][-1]
                mid = _separation_at(t1, t2, (prev[0] + hit[0]) / 2)
                if mid and _is_breach(*mid, lateral_min_nm, vertical_min_ft):
                    events[-1].append(hit)
                    continue
            events.append([hit])

        for event in events:
            t, h, v, s1, s2 = min(event, key=lambda x: x[1])
            conflicts.append(
                Conflict(
                    id=f"{ac1}-{ac2}@{round(t)}",
                    aircraft_1=ac1,
                    aircraft_2=ac2,
                    time_s=round(t, 3),
                    horizontal_distance_nm=round(h, 3),
                    vertical_distance_ft=round(v, 1),
                    segment_1=s1,
                    segment_2=s2,
                )
            )
    return sorted(conflicts, key=lambda c: c.time_s)
