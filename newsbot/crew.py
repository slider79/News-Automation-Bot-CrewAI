"""The crew: three agents, one tool each stage, run in sequence.

The division of labour follows the pipeline rather than inventing roles for the
sake of having them. A researcher finds what happened, an editor decides what is
worth saying and says it briefly, and a distributor delivers it. Each agent gets
only the tools its own job needs, which is what stops the editor from posting to
Slack before the digest is finished.
"""

from __future__ import annotations

from crewai import Agent, Crew, Process, Task

from .config import DEFAULT_GROQ_MODEL, optional, require
from .tools import (
    news_fetcher_tool,
    sheets_logger_tool,
    slack_bot_tool,
    summarizer_tool,
)


GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def build_llm():
    """Groq, reached through CrewAI's native OpenAI provider.

    The obvious spelling, `model="groq/llama-3.3-70b-versatile"`, does not work
    on CrewAI 1.x: Groq is not one of its native providers, and the LiteLLM
    fallback that used to cover everything else is no longer installed with the
    package. Rather than pull LiteLLM back in for one prefix, this points the
    native OpenAI provider at Groq's OpenAI compatible endpoint, which is what
    that endpoint exists for. Verified against the live API.
    """
    from crewai import LLM

    return LLM(
        model=f"openai/{optional('GROQ_MODEL', DEFAULT_GROQ_MODEL)}",
        base_url=GROQ_BASE_URL,
        api_key=require(
            "GROQ_API_KEY",
            "Create a free key at console.groq.com and set it in the environment.",
        ),
        temperature=0.2,
    )


def build_agents(llm) -> tuple[Agent, Agent, Agent]:
    researcher = Agent(
        role="News Researcher",
        goal="Find the most important news published today about {topic}.",
        backstory=(
            "You have run a newsroom's morning wire for years. You know that the "
            "first job is coverage, not opinion: find what actually happened, from "
            "sources that name themselves, and leave the judgement to the editor."
        ),
        tools=[news_fetcher_tool],
        llm=llm,
        allow_delegation=False,
        verbose=True,
        max_iter=4,
    )

    editor = Agent(
        role="News Editor",
        goal="Turn raw articles about {topic} into a short, honest digest.",
        backstory=(
            "You cut copy for a living. You merge two reports of the same event "
            "into one, you delete anything that is an advertisement wearing a "
            "headline, and you never let a summary claim more than its source did."
        ),
        tools=[summarizer_tool],
        llm=llm,
        allow_delegation=False,
        verbose=True,
        max_iter=4,
    )

    distributor = Agent(
        role="Newsroom Distributor",
        goal="Deliver the digest to Slack and record it in the spreadsheet.",
        backstory=(
            "You are the person who makes sure the work reaches the people who "
            "asked for it, and that there is a record afterwards. You deliver "
            "exactly what the editor approved, without rewriting it on the way."
        ),
        tools=[slack_bot_tool, sheets_logger_tool],
        llm=llm,
        allow_delegation=False,
        verbose=True,
        max_iter=5,
    )

    return researcher, editor, distributor


def build_tasks(researcher: Agent, editor: Agent, distributor: Agent) -> list[Task]:
    fetch = Task(
        description=(
            "Call the News Fetcher tool exactly once, with topic '{topic}' and "
            "count {count}. The articles are kept for the next stage, so do not "
            "copy them out, do not summarise them, and do not add any of your own."
        ),
        expected_output="One line saying how many articles were found.",
        agent=researcher,
    )

    summarise = Task(
        description=(
            "Call the Intelligent Summarizer tool exactly once. It takes no "
            "arguments: it reads the articles the News Fetcher collected. Do not "
            "write summaries yourself, and never invent a story that was not "
            "fetched, however thin the day's news looks."
        ),
        expected_output="One line saying how many stories the digest contains.",
        agent=editor,
        context=[fetch],
    )

    distribute = Task(
        description=(
            "Call the Slack Bot tool once with the topic '{topic}', then call the "
            "Google Sheets Logger tool once. Both read the finished digest "
            "themselves. If a tool returns a line starting with ERROR, report that "
            "error rather than retrying it."
        ),
        expected_output=(
            "Two short lines: what the Slack Bot reported, and what the Google "
            "Sheets Logger reported."
        ),
        agent=distributor,
        context=[summarise],
    )

    return [fetch, summarise, distribute]


def build_crew(verbose: bool = True) -> Crew:
    """Assemble the crew. Memory is off deliberately.

    CrewAI's memory would add a vector store and an embedding model to every
    run, and this pipeline has nothing to remember between runs: each one starts
    from a fresh search. Leaving it off keeps the install small enough to matter
    and the run time down.
    """
    llm = build_llm()
    researcher, editor, distributor = build_agents(llm)

    return Crew(
        agents=[researcher, editor, distributor],
        tasks=build_tasks(researcher, editor, distributor),
        process=Process.sequential,
        memory=False,
        cache=False,
        verbose=verbose,
    )


__all__ = ["build_crew", "build_agents", "build_tasks", "build_llm"]
