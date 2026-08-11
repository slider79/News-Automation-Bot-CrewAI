"""Tool 2: SummarizerTool."""

from __future__ import annotations

from crewai.tools import tool

from .. import record
from ..config import ConfigError
from ..core.summarising import SummariseError, summarise_articles


@tool("Intelligent Summarizer")
def summarizer_tool(topic: str = "") -> str:
    """Summarise the articles the News Fetcher collected.

    Takes only the topic, for labelling. The articles themselves are read from
    this run, so there is nothing to copy or paste in. It writes a factual
    headline, a two or three sentence summary and up to three key points for
    each story, merges articles covering the same event, drops anything that is
    not news, and keeps every source url exactly as the search returned it.
    Call this once, after the News Fetcher.
    """
    run = record.current()
    if topic and not run.topic:
        run.topic = topic

    if not run.articles:
        message = "there are no articles to summarise"
        run.note_error("summarise", message)
        return f"ERROR: {message}. Run the News Fetcher first."

    try:
        items = summarise_articles(run.articles)
    except (SummariseError, ConfigError) as exc:
        run.note_error("summarise", str(exc))
        return f"ERROR: {exc}"

    run.items = items
    listing = "\n".join(f"{i}. {item.headline}" for i, item in enumerate(items, start=1))
    return f"Summarised {len(run.articles)} articles into {len(items)} stories:\n{listing}"
