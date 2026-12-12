"""Custom CrewAI tools.

Each tool is a thin wrapper around atc_flow.engine: the numbers (trajectories,
separations, costs) are computed in code, never by the LLM. Tools take few,
simple arguments and read the rest from the intermediate files, which keeps
tool calls reliable for smaller models such as Qwen.
"""

from __future__ import annotations

from typing import Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from atc_flow import workspace as ws
from atc_flow.engine.assessment import assess_conflicts
from atc_flow.engine.data import load_scenario
from atc_flow.engine.detection import detect_conflicts
from atc_flow.engine.report import collect_run
from atc_flow.engine.maneuvers import (
    accept,
    apply_maneuvers,
    evaluate_candidate,
    generate_candidates,
)
from atc_flow.models import Maneuver, ManeuverType


def _find_conflict(conflict_id: str):
    for c in ws.load_conflicts().conflicts:
        if c.id == conflict_id:
            return c
    raise ValueError(f"Unknown conflict_id {conflict_id!r}")


# ---------------------------------------------------------------- Data Management
class _ScenarioDirInput(BaseModel):
    scenario_dir: str = Field(..., description="Folder containing airspace.graphml, aircraft.json and flight_plans.json")


class LoadScenarioTool(BaseTool):
    name: str = "load_scenario"
    description: str = (
        "Load the airspace graph, aircraft and flight plans from a scenario folder, "
        "normalise them and save output/01_scenario.json. Returns counts and waypoint ids."
    )
    args_schema: Type[BaseModel] = _ScenarioDirInput

    def _run(self, scenario_dir: str) -> str:
        s = load_scenario(scenario_dir)
        ws.save(s, ws.scenario_path())
        return ws.dumps({
            "scenario": s.name,
            "waypoints": [w.id for w in s.waypoints],
            "edges": len(s.edges),
            "aircraft": [a.id for a in s.aircraft],
            "flight_plans": [p.aircraft_id for p in s.flight_plans],
        })


class CheckConsistencyTool(BaseTool):
    name: str = "check_consistency"
    description: str = (
        "Run the consistency checks on the loaded scenario: unknown aircraft, unknown "
        "waypoints, missing airspace edges, altitudes above the aircraft ceiling, "
        "duplicate plans. Returns each issue with severity 'error' or 'warning'."
    )

    def _run(self) -> str:
        s = ws.load_scenario()
        return ws.dumps({
            "issues": s.issues,
            "accepted": [p.aircraft_id for p in s.valid_flight_plans()],
        })


# ---------------------------------------------------------------- Surveillance
class DetectConflictsTool(BaseTool):
    name: str = "detect_conflicts"
    description: str = (
        "Build 4D trajectories for the current flight plans and return every predicted "
        "loss of separation (< 5 NM horizontally AND < 1000 ft vertically), with time, "
        "distances and the route segments involved."
    )

    def _run(self) -> str:
        conflicts = detect_conflicts(ws.load_scenario(), ws.load_plans())
        return ws.dumps({"count": len(conflicts), "conflicts": conflicts})


class AssessConflictsTool(BaseTool):
    name: str = "assess_conflicts"
    description: str = (
        "Compute severity indicators for the current conflicts: a severity score "
        "(0-1, from horizontal and vertical closeness), a severity label and a "
        "suggested priority (most severe first, earlier first on ties)."
    )

    def _run(self) -> str:
        conflicts = detect_conflicts(ws.load_scenario(), ws.load_plans())
        return ws.dumps(assess_conflicts(conflicts))


# ---------------------------------------------------------------- Tactical Resolution
class _ConflictIdInput(BaseModel):
    conflict_id: str = Field(..., description="Conflict id, e.g. 'IBE101-VLG202@180'")


class GenerateManeuversTool(BaseTool):
    name: str = "generate_maneuvers"
    description: str = (
        "List feasible candidate manoeuvres for one conflict (altitude change, departure "
        "delay or speed change, for either aircraft) with their cost, cheapest first."
    )
    args_schema: Type[BaseModel] = _ConflictIdInput

    def _run(self, conflict_id: str) -> str:
        s, plans = ws.load_scenario(), ws.load_plans()
        cands = generate_candidates(s, plans, _find_conflict(conflict_id))
        return ws.dumps({"conflict_id": conflict_id, "candidates": cands[:10]})


class _ManeuverInput(BaseModel):
    conflict_id: str = Field(..., description="Conflict the manoeuvre should resolve")
    aircraft_id: str
    type: ManeuverType
    value: float = Field(..., description="New altitude (ft), delay (s) or new speed (kt)")


class ValidateManeuverTool(BaseTool):
    name: str = "validate_maneuver"
    description: str = (
        "Simulate ONE manoeuvre against the whole traffic picture. Reports whether it "
        "is within aircraft limits, whether it removes the target conflict, and how "
        "many new conflicts it creates. 'accepted' is true only if all three pass."
    )
    args_schema: Type[BaseModel] = _ManeuverInput

    def _run(self, conflict_id: str, aircraft_id: str, type: ManeuverType, value: float) -> str:
        m = Maneuver(aircraft_id=aircraft_id, type=type, value=value)
        check = evaluate_candidate(ws.load_scenario(), ws.load_plans(), _find_conflict(conflict_id), m)
        return ws.dumps({**check.model_dump(), "accepted": accept(check)})


class _PlanInput(BaseModel):
    maneuvers: list[Maneuver] = Field(..., description="All manoeuvres you intend to select")


class CheckCombinedPlanTool(BaseTool):
    name: str = "check_combined_plan"
    description: str = (
        "Apply ALL selected manoeuvres together and re-run detection. Use it before "
        "giving your final answer: manoeuvres that are safe one by one can still "
        "conflict with each other."
    )
    args_schema: Type[BaseModel] = _PlanInput

    def _run(self, maneuvers: list[Maneuver]) -> str:
        s = ws.load_scenario()
        ms = [Maneuver.model_validate(m) for m in maneuvers]
        remaining = detect_conflicts(s, apply_maneuvers(ws.load_plans(), ms))
        return ws.dumps({"remaining_conflicts": len(remaining), "conflicts": remaining})


# ---------------------------------------------------------------- Reporting
class ReadRunArtifactsTool(BaseTool):
    name: str = "read_run_artifacts"
    description: str = (
        "Return everything the earlier crews produced: the scenario, data issues, "
        "conflicts found in each pass, the manoeuvres chosen and rejected, and the "
        "final flight plans."
    )

    def _run(self) -> str:
        return ws.dumps(collect_run())
