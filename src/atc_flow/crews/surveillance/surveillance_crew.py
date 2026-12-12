from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from atc_flow.llm import get_llm
from atc_flow.models import ConflictAssessment
from atc_flow.tools import AssessConflictsTool, DetectConflictsTool


@CrewBase
class SurveillanceCrew:
    """Detects losses of separation and ranks them for resolution.

    Runs once on the filed plans and again after every resolution pass: it is
    the independent, whole-airspace re-check of the Tactical crew's output.
    """

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def conflict_detector(self) -> Agent:
        return Agent(config=self.agents_config["conflict_detector"], tools=[DetectConflictsTool()], llm=get_llm())  # type: ignore[index]

    @agent
    def conflict_assessor(self) -> Agent:
        return Agent(config=self.agents_config["conflict_assessor"], tools=[AssessConflictsTool()], llm=get_llm())  # type: ignore[index]

    @task
    def detection_task(self) -> Task:
        return Task(config=self.tasks_config["detection_task"])  # type: ignore[index]

    @task
    def assessment_task(self) -> Task:
        return Task(config=self.tasks_config["assessment_task"], output_pydantic=ConflictAssessment)  # type: ignore[index]

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=True)
