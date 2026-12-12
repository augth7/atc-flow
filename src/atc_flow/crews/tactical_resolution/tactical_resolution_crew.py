from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from atc_flow.llm import get_llm
from atc_flow.models import ResolutionPlan
from atc_flow.tools import (
    CheckCombinedPlanTool,
    GenerateManeuversTool,
    ValidateManeuverTool,
)


@CrewBase
class TacticalResolutionCrew:
    """Proposes manoeuvres and validates them before anything is applied.

    Validation here is per candidate (does this manoeuvre fix its conflict
    without creating a new one, within aircraft limits?). The Surveillance
    crew then re-checks the whole airspace with the selected manoeuvres
    applied, so a mistake in this crew cannot reach the report unnoticed.
    """

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def resolution_planner(self) -> Agent:
        return Agent(config=self.agents_config["resolution_planner"], tools=[GenerateManeuversTool()], llm=get_llm())  # type: ignore[index]

    @agent
    def resolution_validator(self) -> Agent:
        return Agent(  # type: ignore[index]
            config=self.agents_config["resolution_validator"],
            tools=[ValidateManeuverTool(), CheckCombinedPlanTool()],
            llm=get_llm(),
        )

    @task
    def planning_task(self) -> Task:
        return Task(config=self.tasks_config["planning_task"])  # type: ignore[index]

    @task
    def validation_task(self) -> Task:
        return Task(config=self.tasks_config["validation_task"], output_pydantic=ResolutionPlan)  # type: ignore[index]

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=True)
