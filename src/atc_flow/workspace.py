"""Intermediate files exchanged between crews.

Each crew writes its result to output/ and the next crew (or its tools)
reads it from there, so a single crew can be run and tested on its own.

    01_scenario.json             Data Management     normalised scenario
    01_data_validation.json      Data Management     validation summary
    current_flight_plans.json    flow                plans after applied manoeuvres
    02_conflicts_iter{N}.json    Surveillance        assessed conflicts, pass N
    03_resolutions_iter{N}.json  Tactical Resolution chosen/rejected manoeuvres
    04_atc_report.md             Reporting           final report
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from atc_flow.models import ConflictAssessment, FlightPlan, ResolutionPlan, Scenario

_PLANS = TypeAdapter(list[FlightPlan])


def output_dir() -> Path:
    d = Path(os.environ.get("ATC_OUTPUT_DIR", "output"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def scenario_path() -> Path:
    return output_dir() / "01_scenario.json"


def validation_path() -> Path:
    return output_dir() / "01_data_validation.json"


def plans_path() -> Path:
    return output_dir() / "current_flight_plans.json"


def conflicts_path(iteration: int) -> Path:
    return output_dir() / f"02_conflicts_iter{iteration}.json"


def resolutions_path(iteration: int) -> Path:
    return output_dir() / f"03_resolutions_iter{iteration}.json"


def report_path() -> Path:
    return output_dir() / "04_atc_report.md"


def save(model: BaseModel, path: Path) -> Path:
    path.write_text(model.model_dump_json(indent=2))
    return path


def save_plans(plans: list[FlightPlan]) -> Path:
    plans_path().write_bytes(_PLANS.dump_json(plans, indent=2))
    return plans_path()


def load_scenario() -> Scenario:
    return Scenario.model_validate_json(scenario_path().read_text())


def load_plans() -> list[FlightPlan]:
    if plans_path().exists():
        return _PLANS.validate_json(plans_path().read_text())
    return load_scenario().valid_flight_plans()


def latest_iteration() -> int:
    found = [int(p.stem.rsplit("iter", 1)[1]) for p in output_dir().glob("02_conflicts_iter*.json")]
    return max(found, default=0)


def load_conflicts(iteration: int | None = None) -> ConflictAssessment:
    n = iteration or latest_iteration()
    return ConflictAssessment.model_validate_json(conflicts_path(n).read_text())


def load_resolutions(iteration: int) -> ResolutionPlan:
    return ResolutionPlan.model_validate_json(resolutions_path(iteration).read_text())


def dumps(obj) -> str:
    """Compact JSON for tool results (keeps prompts short for small models)."""
    if isinstance(obj, BaseModel):
        return obj.model_dump_json()
    return json.dumps(obj, default=lambda o: o.model_dump() if isinstance(o, BaseModel) else str(o))
