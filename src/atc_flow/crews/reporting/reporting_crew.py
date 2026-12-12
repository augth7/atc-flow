from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from atc_flow.llm import get_llm
from atc_flow.tools import ReadRunArtifactsTool


@CrewBase
class ReportingCrew:
    """Turns the run's intermediate files into the final Markdown report.

    Two agents instead of one (lecturer feedback): the analyst works out what
    happened and the final clearance of each flight; the writer presents it.
    """

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def traffic_analyst(self) -> Agent:
        return Agent(config=self.agents_config["traffic_analyst"], tools=[ReadRunArtifactsTool()], llm=get_llm())  # type: ignore[index]

    @agent
    def report_writer(self) -> Agent:
        return Agent(config=self.agents_config["report_writer"], llm=get_llm())  # type: ignore[index]

    @task
    def analysis_task(self) -> Task:
        return Task(config=self.tasks_config["analysis_task"])  # type: ignore[index]

    @task
    def writing_task(self) -> Task:
        return Task(config=self.tasks_config["writing_task"])  # type: ignore[index]

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=True)
