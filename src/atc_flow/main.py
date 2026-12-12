#!/usr/bin/env python
"""ATC Conflict Detection & Resolution flow.

    ingest_data ──► detect_conflicts ──► route_after_surveillance (router)
                         ▲                 ├─ "no_conflicts" ───────────► generate_report
                         │                 ├─ "max_iterations_reached" ─► generate_report
                         │                 └─ "conflicts_found"
                         │                        ▼
                         └──── "recheck" ◄── resolve_conflicts (router)

Two execution modes:
  llm      every step runs its CrewAI crew (needs ATC_MODEL in .env)
  offline  every step runs the deterministic engine behind the crews' tools;
           no LLM, used for tests, the flow plot and as a reference result
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import Literal

from crewai.flow import Flow, listen, or_, router, start
from dotenv import load_dotenv
from pydantic import BaseModel

from atc_flow import workspace as ws
from atc_flow.engine.assessment import assess_conflicts
from atc_flow.engine.data import load_scenario
from atc_flow.engine.detection import detect_conflicts
from atc_flow.engine.maneuvers import apply_maneuvers, is_feasible, resolve_greedy
from atc_flow.engine.report import render_markdown
from atc_flow.models import (
    AssessedConflict,
    ConflictAssessment,
    DataValidationSummary,
    ResolutionPlan,
)

DEFAULT_SCENARIO = "data/scenarios/multi_conflict"


class ATCState(BaseModel):
    scenario_dir: str = DEFAULT_SCENARIO
    mode: Literal["llm", "offline"] = "llm"
    max_iterations: int = 3
    iteration: int = 0
    conflict_count: int = 0
    termination_reason: str = ""
    report_path: str = ""


class ATCFlow(Flow[ATCState]):
    # ------------------------------------------------------------------ 1. Data Management
    @start()
    def ingest_data(self):
        print(f"[flow] Data Management Crew: {self.state.scenario_dir} ({self.state.mode})")
        if self.state.mode == "llm":
            from atc_flow.crews.data_management.data_management_crew import DataManagementCrew

            out = _kick(DataManagementCrew, {"scenario_dir": self.state.scenario_dir})
            summary = getattr(out, "pydantic", None)
            if isinstance(summary, DataValidationSummary):
                ws.save(summary, ws.validation_path())

        # The scenario file is ground truth whatever the agents say about it.
        scenario = load_scenario(self.state.scenario_dir)
        ws.save(scenario, ws.scenario_path())
        ws.save_plans(scenario.valid_flight_plans())
        if not ws.validation_path().exists():  # offline mode, or the crew failed
            accepted = [p.aircraft_id for p in scenario.valid_flight_plans()]
            ws.save(
                DataValidationSummary(
                    scenario_name=scenario.name,
                    aircraft_count=len(scenario.aircraft),
                    accepted_flight_plans=accepted,
                    rejected_flight_plans=[p.aircraft_id for p in scenario.flight_plans if p.aircraft_id not in accepted],
                    issues=scenario.issues,
                    ready_for_surveillance=len(accepted) >= 2,
                ),
                ws.validation_path(),
            )

    # ------------------------------------------------------------------ 2. Surveillance & Conflict
    @listen(or_(ingest_data, "recheck"))
    def run_surveillance(self):
        self.state.iteration += 1
        n = self.state.iteration
        print(f"[flow] Surveillance & Conflict Crew: pass {n}")

        truth = assess_conflicts(detect_conflicts(ws.load_scenario(), ws.load_plans()))
        if self.state.mode == "llm" and truth:
            from atc_flow.crews.surveillance.surveillance_crew import SurveillanceCrew

            out = _kick(SurveillanceCrew, {"iteration": n})
            assessed = _reconcile_assessment(getattr(out, "pydantic", None), truth)
        else:
            assessed = truth

        ws.save(ConflictAssessment(iteration=n, conflicts=assessed), ws.conflicts_path(n))
        self.state.conflict_count = len(assessed)
        print(f"[flow]   {len(assessed)} conflict(s)")

    @router(run_surveillance)
    def route_after_surveillance(self) -> Literal["no_conflicts", "conflicts_found", "max_iterations_reached"]:
        if self.state.conflict_count == 0:
            self.state.termination_reason = "no conflicts remain"
            return "no_conflicts"
        if self.state.iteration > self.state.max_iterations:
            self.state.termination_reason = (
                f"resolution limit of {self.state.max_iterations} passes reached with "
                f"{self.state.conflict_count} conflict(s) unresolved"
            )
            return "max_iterations_reached"
        return "conflicts_found"

    # ------------------------------------------------------------------ 3. Tactical Resolution
    @router("conflicts_found")
    def resolve_conflicts(self) -> Literal["recheck"]:
        n = self.state.iteration
        print(f"[flow] Tactical Resolution Crew: pass {n}")
        scenario, plans = ws.load_scenario(), ws.load_plans()
        conflicts = ws.load_conflicts(n).conflicts

        if self.state.mode == "llm":
            from atc_flow.crews.tactical_resolution.tactical_resolution_crew import TacticalResolutionCrew

            listing = "\n".join(f"{c.priority}. {c.id} ({c.severity})" for c in conflicts)
            out = _kick(TacticalResolutionCrew, {"iteration": n, "conflicts": listing})
            result = getattr(out, "pydantic", None)
            plan = result if isinstance(result, ResolutionPlan) else resolve_greedy(scenario, plans, conflicts, iteration=n)
        else:
            plan = resolve_greedy(scenario, plans, conflicts, iteration=n)

        # Apply only manoeuvres for known aircraft that respect their limits.
        # Whether they actually remove the conflicts is decided by the
        # Surveillance crew on the next pass, not taken on trust.
        aircraft = scenario.aircraft_by_id()
        by_id = {p.aircraft_id: p for p in plans}
        applicable = [
            m for m in plan.chosen_maneuvers()
            if m.aircraft_id in by_id and is_feasible(m, by_id[m.aircraft_id], aircraft[m.aircraft_id])[0]
        ]
        ws.save(plan, ws.resolutions_path(n))
        ws.save_plans(apply_maneuvers(plans, applicable))
        print(f"[flow]   applied {len(applicable)} manoeuvre(s); re-checking")
        return "recheck"

    # ------------------------------------------------------------------ 4. Reporting
    @listen(or_("no_conflicts", "max_iterations_reached"))
    def generate_report(self):
        print(f"[flow] Reporting Crew ({self.state.termination_reason})")
        if self.state.mode == "llm":
            from atc_flow.crews.reporting.reporting_crew import ReportingCrew

            out = _kick(ReportingCrew, {"termination_reason": self.state.termination_reason})
            markdown = getattr(out, "raw", "") or render_markdown()
            markdown += _callsign_check(markdown)
        else:
            markdown = render_markdown()
        ws.report_path().write_text(markdown)
        self.state.report_path = str(ws.report_path())
        print(f"[flow] Report written to {self.state.report_path}")
        return self.state.report_path


def _callsign_check(markdown: str) -> str:
    """Flag callsigns in the LLM-written report that are not in the scenario
    (e.g. a mistyped RYR304). Returns a note to append, or ''."""
    known = {a.id for a in ws.load_scenario().aircraft}
    unknown = sorted(set(re.findall(r"\b[A-Z]{3}\d{3}\b", markdown)) - known)
    if not unknown:
        return ""
    print(f"[flow]   report mentions unknown callsign(s): {', '.join(unknown)}")
    return (
        "\n\n> **Validation note (automatic):** the report mentions "
        f"{', '.join(unknown)}, which is not an aircraft in this scenario.\n"
    )


def _kick(crew_cls, inputs: dict):
    """Run a crew; on failure (endpoint down, bad output) return None so the
    calling step falls back to the deterministic engine instead of aborting."""
    try:
        return crew_cls().crew().kickoff(inputs=inputs)
    except Exception as exc:  # noqa: BLE001 - any crew failure means "use the engine"
        print(f"[flow]   {crew_cls.__name__} failed ({exc}); using deterministic engine for this step")
        return None


def _reconcile_assessment(llm_output, truth: list[AssessedConflict]) -> list[AssessedConflict]:
    """Keep the agents' priorities and rationales, but never their numbers.

    Conflicts the LLM invented are dropped, ones it missed are appended with
    the tool's priority, and all distances come from the detector.
    """
    by_id = {c.id: c for c in truth}
    ranked: list[AssessedConflict] = []
    if isinstance(llm_output, ConflictAssessment):
        for c in sorted(llm_output.conflicts, key=lambda c: c.priority):
            if c.id in by_id and all(r.id != c.id for r in ranked):
                ranked.append(by_id[c.id].model_copy(update={"rationale": c.rationale}))
    ranked += [c for c in truth if all(r.id != c.id for r in ranked)]
    return [c.model_copy(update={"priority": i + 1}) for i, c in enumerate(ranked)]


def _clean_output_dir() -> None:
    for f in ws.output_dir().glob("0*_*"):
        f.unlink()
    ws.plans_path().unlink(missing_ok=True)


def kickoff():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run the ATC conflict detection and resolution flow")
    parser.add_argument("scenario_dir", nargs="?", default=os.environ.get("ATC_SCENARIO", DEFAULT_SCENARIO))
    parser.add_argument("--offline", action="store_true", help="deterministic pipeline, no LLM")
    parser.add_argument("--max-iterations", type=int, default=3)
    args = parser.parse_args()
    if not Path(args.scenario_dir).is_dir():
        parser.error(f"scenario folder not found: {args.scenario_dir}")

    _clean_output_dir()
    mode = "offline" if args.offline or os.environ.get("ATC_MODE") == "offline" else "llm"
    ATCFlow().kickoff(
        inputs={"scenario_dir": args.scenario_dir, "mode": mode, "max_iterations": args.max_iterations}
    )


def plot():
    """`crewai flow plot` calls this. CrewAI renders into a temp folder, so
    the page and its assets are copied to docs/flow_plot/ to ship with the code."""
    import shutil

    rendered = Path(ATCFlow().plot("crewai_flow.html", show=False))
    target = Path("docs/flow_plot")
    shutil.copytree(rendered.parent, target, dirs_exist_ok=True)
    print(f"Flow plot written to {target / rendered.name}")


if __name__ == "__main__":
    kickoff()
