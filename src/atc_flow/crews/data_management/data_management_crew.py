from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from atc_flow.llm import get_llm
from atc_flow.models import DataValidationSummary
from atc_flow.tools import CheckConsistencyTool, LoadScenarioTool


@CrewBase
class DataManagementCrew:
    """Loads the input files and decides which flight plans are fit to process.

    Two agents instead of one (lecturer feedback): loading/normalising and
    judging data quality are separate tasks with separate tools.
    """

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def data_loader(self) -> Agent:
        return Agent(config=self.agents_config["data_loader"], tools=[LoadScenarioTool()], llm=get_llm())  # type: ignore[index]

    @agent
    def data_validator(self) -> Agent:
        return Agent(config=self.agents_config["data_validator"], tools=[CheckConsistencyTool()], llm=get_llm())  # type: ignore[index]

    @task
    def load_task(self) -> Task:
        return Task(config=self.tasks_config["load_task"])  # type: ignore[index]

    @task
    def validate_task(self) -> Task:
        return Task(config=self.tasks_config["validate_task"], output_pydantic=DataValidationSummary)  # type: ignore[index]

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=True)
