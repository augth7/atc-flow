"""Collect the run's intermediate files and compute clearance status.

collect_run() feeds the Reporting Crew's tool. render_markdown() is the
deterministic report used in offline mode; the crew writes its own version.
"""

from __future__ import annotations

from atc_flow import workspace as ws


def clearance_status() -> dict[str, str]:
    scenario = ws.load_scenario()
    original = {p.aircraft_id: p for p in scenario.flight_plans}
    final = {p.aircraft_id: p for p in ws.load_plans()}
    last = ws.load_conflicts() if ws.latest_iteration() else None
    in_conflict = {a for c in (last.conflicts if last else []) for a in (c.aircraft_1, c.aircraft_2)}

    status = {}
    for ac, plan in original.items():
        if ac not in final:
            status[ac] = "REJECTED (invalid input data)"
        elif ac in in_conflict:
            status[ac] = "NOT CLEARED (unresolved conflict)"
        elif final[ac] != plan:
            status[ac] = "CLEARED WITH AMENDMENT"
        else:
            status[ac] = "CLEARED AS FILED"
    return status


def collect_run() -> dict:
    scenario = ws.load_scenario()
    passes = []
    for n in range(1, ws.latest_iteration() + 1):
        entry = {"iteration": n, "conflicts": ws.load_conflicts(n).conflicts}
        if ws.resolutions_path(n).exists():
            entry["resolutions"] = ws.load_resolutions(n).resolutions
        passes.append(entry)
    return {
        "scenario": scenario.name,
        "waypoints": len(scenario.waypoints),
        "edges": len(scenario.edges),
        "aircraft": scenario.aircraft,
        "filed_flight_plans": scenario.flight_plans,
        "data_issues": scenario.issues,
        "passes": passes,
        "final_flight_plans": ws.load_plans(),
        "clearance": clearance_status(),
    }


def _fmt_time(s: float) -> str:
    return f"T+{int(s // 60):02d}:{int(s % 60):02d}"


def render_markdown(run: dict | None = None) -> str:
    run = run or collect_run()
    first = run["passes"][0]["conflicts"] if run["passes"] else []
    last = run["passes"][-1]["conflicts"] if run["passes"] else []
    out = [
        f"# Air Traffic Control Report: `{run['scenario']}`",
        "",
        "## 1. Airspace situation",
        f"- Airspace: {run['waypoints']} waypoints, {run['edges']} directed routes",
        f"- Flight plans filed: {len(run['filed_flight_plans'])}; "
        f"accepted: {len(run['final_flight_plans'])}",
        f"- Separation minima: 5 NM horizontal and 1,000 ft vertical",
        f"- Detection passes: {len(run['passes'])}",
        "",
    ]
    if run["data_issues"]:
        out += ["### Input data issues", "", "| Aircraft | Severity | Issue |", "|---|---|---|"]
        out += [f"| {i.aircraft_id or '-'} | {i.severity} | {i.message} |" for i in run["data_issues"]]
        out.append("")

    out += ["## 2. Detected conflicts", ""]
    if not first:
        out += ["No loss of separation predicted. The resolution stage was skipped.", ""]
    else:
        out += ["| Priority | Conflict | Time | Horizontal | Vertical | Severity |", "|---|---|---|---|---|---|"]
        out += [
            f"| {c.priority} | {c.aircraft_1} / {c.aircraft_2} | {_fmt_time(c.time_s)} | "
            f"{c.horizontal_distance_nm:.2f} NM | {c.vertical_distance_ft:.0f} ft | {c.severity} |"
            for c in first
        ]
        out.append("")

    resolved = [p for p in run["passes"] if "resolutions" in p]
    if resolved:
        out += ["## 3. Proposed resolutions", ""]
        for p in resolved:
            out += [f"### Pass {p['iteration']}", ""]
            for r in p["resolutions"]:
                if r.chosen:
                    m = r.chosen
                    unit = {"altitude_change": "ft", "departure_delay": "s delay", "speed_change": "kt"}[m.type]
                    action = f"{m.aircraft_id}: {m.type.replace('_', ' ')} to {m.value:.0f} {unit}"
                else:
                    action = "no new manoeuvre"
                out.append(f"- **{r.conflict_id}**: {r.status}. {action}. {r.rationale}")
                for c in r.rejected:
                    reason = c.notes or ("does not remove the conflict" if not c.resolves_target else "rejected")
                    out.append(f"  - rejected {c.maneuver.aircraft_id} {c.maneuver.type} {c.maneuver.value:.0f}: {reason}")
            out.append("")

    out += ["## 4. Final clearance status", "", "| Aircraft | Status |", "|---|---|"]
    out += [f"| {ac} | {st} |" for ac, st in run["clearance"].items()]
    out += ["", f"Unresolved conflicts after the last pass: **{len(last)}**", ""]
    return "\n".join(out)
