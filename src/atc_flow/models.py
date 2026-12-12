"""Shared Pydantic models.

Every crew reads and writes these models, and every intermediate file in
output/ is one of them serialised to JSON. That is what lets each crew be
run and tested on its own from the previous crew's file.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# Separation minima (ICAO Doc 4444). A conflict exists only when BOTH are
# breached at the same instant. Comparisons are strict: aircraft exactly
# 1,000 ft apart are separated.
LATERAL_MIN_NM = 5.0
VERTICAL_MIN_FT = 1000.0


# --------------------------------------------------------------------------
# Data Management Crew
# --------------------------------------------------------------------------
class Waypoint(BaseModel):
    id: str
    latitude: float
    longitude: float


class Edge(BaseModel):
    source: str
    target: str
    distance_nm: float


class Aircraft(BaseModel):
    id: str
    speed_kt: float
    # Optional performance limits. When absent, tools fall back to defaults.
    min_speed_kt: float | None = None
    max_speed_kt: float | None = None
    max_altitude_ft: float | None = None


class FlightPlan(BaseModel):
    aircraft_id: str
    route: list[str]
    departure_time_s: float
    cruise_altitude_ft: float
    # Set by the Tactical Resolution Crew when a manoeuvre changes the speed.
    speed_kt: float | None = None


class ValidationIssue(BaseModel):
    aircraft_id: str | None = None
    severity: Literal["error", "warning"]
    message: str


class Scenario(BaseModel):
    """The normalised scenario (output/01_scenario.json)."""

    name: str
    waypoints: list[Waypoint]
    edges: list[Edge]
    aircraft: list[Aircraft]
    flight_plans: list[FlightPlan]
    issues: list[ValidationIssue] = Field(default_factory=list)

    def aircraft_by_id(self) -> dict[str, Aircraft]:
        return {a.id: a for a in self.aircraft}

    def valid_flight_plans(self) -> list[FlightPlan]:
        rejected = {i.aircraft_id for i in self.issues if i.severity == "error"}
        return [p for p in self.flight_plans if p.aircraft_id not in rejected]


class DataValidationSummary(BaseModel):
    """Structured output of the Data Validation Agent."""

    scenario_name: str
    aircraft_count: int
    accepted_flight_plans: list[str]
    rejected_flight_plans: list[str]
    issues: list[ValidationIssue]
    ready_for_surveillance: bool


# --------------------------------------------------------------------------
# Surveillance & Conflict Crew
# --------------------------------------------------------------------------
class Conflict(BaseModel):
    id: str
    aircraft_1: str
    aircraft_2: str
    time_s: float
    horizontal_distance_nm: float
    vertical_distance_ft: float
    segment_1: list[str]
    segment_2: list[str]


class AssessedConflict(Conflict):
    severity: Literal["low", "medium", "high", "critical"]
    severity_score: float = Field(description="0 (benign) to 1 (collision)")
    priority: int = Field(description="1 = resolve first")
    rationale: str = ""


class ConflictAssessment(BaseModel):
    """Output of the Surveillance & Conflict Crew (output/02_conflicts_iterN.json)."""

    iteration: int
    conflicts: list[AssessedConflict]

    @property
    def has_conflicts(self) -> bool:
        return bool(self.conflicts)


# --------------------------------------------------------------------------
# Tactical Resolution Crew
# --------------------------------------------------------------------------
ManeuverType = Literal["altitude_change", "departure_delay", "speed_change"]


class Maneuver(BaseModel):
    aircraft_id: str
    type: ManeuverType
    value: float = Field(
        description="New altitude in ft, delay in s, or new speed in kt, by type"
    )


class CandidateCheck(BaseModel):
    maneuver: Maneuver
    resolves_target: bool
    new_conflicts: int
    remaining_conflicts: int
    feasible: bool
    cost: float
    notes: str = ""


class ConflictResolution(BaseModel):
    conflict_id: str
    status: Literal["resolved", "unresolved"]
    chosen: Maneuver | None = None
    rejected: list[CandidateCheck] = Field(default_factory=list)
    rationale: str = ""


class ResolutionPlan(BaseModel):
    """Output of the Tactical Resolution Crew (output/03_resolutions_iterN.json)."""

    iteration: int
    resolutions: list[ConflictResolution]

    def chosen_maneuvers(self) -> list[Maneuver]:
        return [r.chosen for r in self.resolutions if r.chosen is not None]
