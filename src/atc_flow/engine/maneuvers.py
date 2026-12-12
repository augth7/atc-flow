"""Candidate manoeuvres, their simulation, and a greedy reference resolver.

The Resolution Planning Agent uses generate_candidates(); the Resolution
Validation Agent uses evaluate_candidate(). resolve_greedy() chains the two
deterministically; it is the offline baseline the LLM crew is compared with.
"""

from __future__ import annotations

from atc_flow.engine.detection import detect_conflicts
from atc_flow.models import (
    Aircraft,
    CandidateCheck,
    Conflict,
    ConflictResolution,
    FlightPlan,
    Maneuver,
    ResolutionPlan,
    Scenario,
)

DEFAULT_MAX_ALTITUDE_FT = 41000.0
MIN_CRUISE_ALTITUDE_FT = 10000.0
ALTITUDE_STEPS_FT = (1000, -1000, 2000, -2000)
DELAY_STEPS_S = (60, 120, 300, 600)
SPEED_FACTORS = (0.9, 1.1, 0.8)

# Cost model: lower is preferred. One altitude level ~ one 60 s delay.
COST_PER_1000_FT = 1.0
COST_PER_MINUTE_DELAY = 1.0
COST_PER_10_PCT_SPEED = 1.5


def _speed_limits(a: Aircraft) -> tuple[float, float]:
    return a.min_speed_kt or a.speed_kt * 0.8, a.max_speed_kt or a.speed_kt * 1.1


def maneuver_cost(m: Maneuver, plan: FlightPlan, a: Aircraft) -> float:
    if m.type == "altitude_change":
        return abs(m.value - plan.cruise_altitude_ft) / 1000 * COST_PER_1000_FT
    if m.type == "departure_delay":
        return m.value / 60 * COST_PER_MINUTE_DELAY
    base = plan.speed_kt or a.speed_kt
    return abs(m.value - base) / base * 10 * COST_PER_10_PCT_SPEED


def is_feasible(m: Maneuver, plan: FlightPlan, a: Aircraft) -> tuple[bool, str]:
    if m.type == "altitude_change":
        ceiling = a.max_altitude_ft or DEFAULT_MAX_ALTITUDE_FT
        if not MIN_CRUISE_ALTITUDE_FT <= m.value <= ceiling:
            return False, f"altitude outside {MIN_CRUISE_ALTITUDE_FT:.0f}-{ceiling:.0f} ft"
    elif m.type == "departure_delay":
        if m.value <= 0:
            return False, "delay must be positive"
    else:
        lo, hi = _speed_limits(a)
        if not lo <= m.value <= hi:
            return False, f"speed outside {lo:.0f}-{hi:.0f} kt"
    return True, ""


def apply_maneuvers(plans: list[FlightPlan], maneuvers: list[Maneuver]) -> list[FlightPlan]:
    by_id = {p.aircraft_id: p.model_copy(deep=True) for p in plans}
    for m in maneuvers:
        p = by_id[m.aircraft_id]
        if m.type == "altitude_change":
            p.cruise_altitude_ft = m.value
        elif m.type == "departure_delay":
            p.departure_time_s += m.value
        else:
            p.speed_kt = m.value
    return [by_id[p.aircraft_id] for p in plans]


def generate_candidates(
    scenario: Scenario, plans: list[FlightPlan], conflict: Conflict
) -> list[Maneuver]:
    """Feasible manoeuvres for either aircraft of the conflict, cheapest first."""
    aircraft = scenario.aircraft_by_id()
    by_id = {p.aircraft_id: p for p in plans}
    out: list[tuple[float, Maneuver]] = []
    for ac in (conflict.aircraft_1, conflict.aircraft_2):
        plan, a = by_id[ac], aircraft[ac]
        speed = plan.speed_kt or a.speed_kt
        options = (
            [Maneuver(aircraft_id=ac, type="altitude_change", value=plan.cruise_altitude_ft + d) for d in ALTITUDE_STEPS_FT]
            + [Maneuver(aircraft_id=ac, type="departure_delay", value=d) for d in DELAY_STEPS_S]
            + [Maneuver(aircraft_id=ac, type="speed_change", value=round(speed * f)) for f in SPEED_FACTORS]
        )
        for m in options:
            if is_feasible(m, plan, a)[0]:
                out.append((maneuver_cost(m, plan, a), m))
    return [m for _, m in sorted(out, key=lambda x: x[0])]


def _same_event(a: Conflict, b: Conflict) -> bool:
    return {a.aircraft_1, a.aircraft_2} == {b.aircraft_1, b.aircraft_2} and (
        a.segment_1 == b.segment_1 and a.segment_2 == b.segment_2
    )


def evaluate_candidate(
    scenario: Scenario,
    plans: list[FlightPlan],
    target: Conflict,
    maneuver: Maneuver,
) -> CandidateCheck:
    """Simulate one manoeuvre against the whole traffic picture."""
    plan = next(p for p in plans if p.aircraft_id == maneuver.aircraft_id)
    a = scenario.aircraft_by_id()[maneuver.aircraft_id]
    feasible, why = is_feasible(maneuver, plan, a)

    before = detect_conflicts(scenario, plans)
    after = detect_conflicts(scenario, apply_maneuvers(plans, [maneuver]))
    resolves = not any(_same_event(target, c) for c in after)
    new = [c for c in after if not any(_same_event(c, b) for b in before)]
    return CandidateCheck(
        maneuver=maneuver,
        resolves_target=resolves,
        new_conflicts=len(new),
        remaining_conflicts=len(after),
        feasible=feasible,
        cost=round(maneuver_cost(maneuver, plan, a), 2),
        notes=why or (f"creates {', '.join(c.id for c in new)}" if new else ""),
    )


def accept(check: CandidateCheck) -> bool:
    return check.feasible and check.resolves_target and check.new_conflicts == 0


def resolve_greedy(
    scenario: Scenario,
    plans: list[FlightPlan],
    conflicts: list[Conflict],
    iteration: int,
    max_candidates: int = 12,
) -> ResolutionPlan:
    """In priority order, take the cheapest candidate that passes validation."""
    current = plans
    resolutions: list[ConflictResolution] = []
    for target in conflicts:
        if not any(_same_event(target, c) for c in detect_conflicts(scenario, current)):
            resolutions.append(
                ConflictResolution(
                    conflict_id=target.id,
                    status="resolved",
                    rationale="already resolved by an earlier manoeuvre",
                )
            )
            continue
        rejected = []
        for m in generate_candidates(scenario, current, target)[:max_candidates]:
            check = evaluate_candidate(scenario, current, target, m)
            if accept(check):
                current = apply_maneuvers(current, [m])
                resolutions.append(
                    ConflictResolution(
                        conflict_id=target.id,
                        status="resolved",
                        chosen=m,
                        rejected=rejected,
                        rationale=f"cheapest safe option (cost {check.cost})",
                    )
                )
                break
            rejected.append(check)
        else:
            resolutions.append(
                ConflictResolution(
                    conflict_id=target.id,
                    status="unresolved",
                    rejected=rejected,
                    rationale="no candidate passed validation",
                )
            )
    return ResolutionPlan(iteration=iteration, resolutions=resolutions)
