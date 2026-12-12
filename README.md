# ATC Conflict Detection & Resolution: a CrewAI multi-agent system

URV MAS practical work 2026-27. The system reads an airspace (GraphML), aircraft and
flight plans (JSON), detects losses of separation (< 5 NM **and** < 1,000 ft at the
same time), resolves them with validated manoeuvres, and writes a Markdown ATC report.
It is an offline analysis: one scenario in, one report out.

## Flow

![flow plot](docs/flow_plot.png)

```
ingest_data ──► run_surveillance ──► route_after_surveillance (router)
                     ▲                 ├─ "no_conflicts" ───────────► generate_report
                     │                 ├─ "max_iterations_reached" ─► generate_report
                     │                 └─ "conflicts_found"
                     │                        ▼
                     └──── "recheck" ◄── resolve_conflicts (router)
```

| Step | Crew | Routing |
|---|---|---|
| `ingest_data` | Data Management | start |
| `run_surveillance` | Surveillance & Conflict | after ingest, and after every resolution pass |
| `route_after_surveillance` | (router) | decides on the conflict count and the pass number |
| `resolve_conflicts` | Tactical Resolution | only when conflicts exist and passes remain |
| `generate_report` | Reporting | when no conflicts remain or the pass limit is reached |

The pass limit (default 3) guarantees termination; conflicts still present then are
reported as unresolved and their aircraft as **NOT CLEARED**.

## Crews and agents

Every crew has two agents with separate tools, and runs sequentially (task 2 receives
task 1 as `context`).

| Crew | Agent | Tools | Structured output |
|---|---|---|---|
| Data Management | Data Integration | `load_scenario` | |
| | Data Validation | `check_consistency` | `DataValidationSummary` |
| Surveillance & Conflict | Conflict Detection | `detect_conflicts` | |
| | Conflict Assessment | `assess_conflicts` | `ConflictAssessment` |
| Tactical Resolution | Resolution Planning | `generate_maneuvers` | |
| | Resolution Validation | `validate_maneuver`, `check_combined_plan` | `ResolutionPlan` |
| Reporting | Traffic Situation Analyst | `read_run_artifacts` | |
| | ATC Report | (none) | Markdown |

### Changes after the Task 1 feedback

- **Continuous vs discrete.** We classify the environment as **continuous**: time,
  position, speed and altitude are real-valued and the detector interpolates between
  waypoints. The waypoint graph only restricts which routes exist. (Our manoeuvre
  generator offers a finite menu of options, but that is our design simplification,
  not a property of the environment.)
- **One agent per crew.** Data Management (load vs. validate) and Reporting (analyse vs.
  write) now have two agents each, so no agent has to do several jobs with one prompt.
- **Validation in the Tactical Resolution crew.** It is now defined as validation of
  each *candidate* by simulation (feasible? removes its conflict? creates none?), plus
  a check of the combined selection. The Surveillance crew's next pass is a separate,
  independent re-check of the whole airspace with the manoeuvres applied. The flow
  never trusts agent numbers: conflicts and distances always come from the detector,
  and agents' priorities are reconciled against it (`_reconcile_assessment` in `main.py`).

## Custom tools and engine

All calculations are in `src/atc_flow/engine/`, wrapped as CrewAI tools in
`src/atc_flow/tools/atc_tools.py`:

- `detection.py`: port of `detect_conflicts` from `ConflictDetection.ipynb`, with strict
  `<` minima (so a 1,000 ft level change is a valid fix), per-plan speed overrides, and
  merging of hits that belong to one continuous loss of separation.
- `assessment.py`: severity score `0.6·(1-h/5) + 0.4·(1-v/1000)`, label, priority.
- `maneuvers.py`: candidate manoeuvres (±1,000/2,000 ft, 60-600 s delay, ±10-20 % speed,
  bounded by aircraft limits), cost model, simulation of a candidate against all
  traffic, and `resolve_greedy`, a deterministic reference resolver.
- `report.py`: collects the run and computes each flight's clearance status.

## Intermediate files (`output/`)

Each crew's result is saved so any crew can be tested alone from the previous file.

| File | Written by |
|---|---|
| `01_scenario.json`, `01_data_validation.json` | Data Management |
| `02_conflicts_iter{N}.json` | Surveillance, pass N |
| `03_resolutions_iter{N}.json` | Tactical Resolution, pass N |
| `current_flight_plans.json` | flow (plans with manoeuvres applied) |
| `04_atc_report.md` | Reporting |

## Input scenarios (`data/scenarios/`)

Each folder holds `airspace.graphml`, `aircraft.json` and `flight_plans.json`.

| Scenario | Purpose |
|---|---|
| `sample_*` | The three examples from the course notebook |
| `multi_conflict` | Our airspace (9 waypoints): a crossing and an overtake |
| `separated` | Same traffic, separated: exercises the no-conflict route |
| `invalid_data` | Unknown aircraft, missing edge, altitude above ceiling |

Regenerate ours with `python scripts/make_scenarios.py`. Aircraft may optionally carry
`min_speed_kt`, `max_speed_kt` and `max_altitude_ft`.

## Running

Requires Python 3.10-3.13.

```bash
pip install -e .                 # or: crewai install  (uses uv)
cp .env.example .env             # then set ATC_MODEL, ATC_BASE_URL, ATC_API_KEY for Qwen

crewai run                                         # LLM mode, default scenario
python -m atc_flow.main data/scenarios/separated   # choose a scenario
python -m atc_flow.main --offline                  # deterministic, no LLM
python -m atc_flow.main --max-iterations 1
crewai flow plot                                   # writes docs/flow_plot/crewai_flow.html
python -m unittest discover tests                  # 9 tests
```

Without installing, prefix commands with `PYTHONPATH=src`.

**Offline mode** runs the same flow and routers with the engine in place of each crew.
It needs no model, so it is used by the tests and as the reference result that the
LLM crews are compared against.

**Robustness in LLM mode.**
- **Engine fallback.** If a crew fails (endpoint down, unusable output), that step logs it and falls back to the engine, so a run always ends in a report.
- **Callsign check.** The report is LLM-written, so the flow checks that every callsign in it exists and appends a note if not.
- **No `strict` tool schemas.** CrewAI marks every tool schema `strict`. The course's vLLM endpoint then never answers a call that offers a tool without arguments, so `llm.py` removes the flag with a CrewAI interceptor.

**Course Qwen endpoint.** `ia.deim.urv.cat` is only reachable through the URV VPN.

## Layout

```
src/atc_flow/
├── main.py            the flow, routers and CLI
├── models.py          Pydantic models shared by all crews
├── workspace.py       paths and load/save of intermediate files
├── llm.py             Qwen / OpenAI-compatible model settings
├── engine/            calculations (no LLM)
├── tools/             CrewAI tool wrappers
└── crews/<crew>/      <crew>_crew.py + config/agents.yaml, tasks.yaml
```
