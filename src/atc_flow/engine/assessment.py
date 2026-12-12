"""Severity indicators and priority ordering for detected conflicts."""

from __future__ import annotations

from typing import Literal

from atc_flow.models import (
    LATERAL_MIN_NM,
    VERTICAL_MIN_FT,
    AssessedConflict,
    Conflict,
)


def severity_score(c: Conflict) -> float:
    """0 at the edge of the separation minima, 1 at zero distance in both axes."""
    h = 1.0 - min(c.horizontal_distance_nm / LATERAL_MIN_NM, 1.0)
    v = 1.0 - min(c.vertical_distance_ft / VERTICAL_MIN_FT, 1.0)
    return round(0.6 * h + 0.4 * v, 3)


Severity = Literal["low", "medium", "high", "critical"]


def severity_label(score: float) -> Severity:
    if score >= 0.8:
        return "critical"
    if score >= 0.6:
        return "high"
    if score >= 0.3:
        return "medium"
    return "low"


def assess_conflicts(conflicts: list[Conflict]) -> list[AssessedConflict]:
    """Rank by severity, then by time (earlier conflicts are more urgent)."""
    scored = sorted(conflicts, key=lambda c: (-severity_score(c), c.time_s))
    return [
        AssessedConflict(
            **c.model_dump(),
            severity_score=severity_score(c),
            severity=severity_label(severity_score(c)),
            priority=i + 1,
        )
        for i, c in enumerate(scored)
    ]
