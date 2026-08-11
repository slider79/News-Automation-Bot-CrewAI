"""Tool 1: NewsFetcherTool."""

from __future__ import annotations

from crewai.tools import tool

from .. import record
from ..config import ConfigError
from ..core.fetching import FetchError, fetch_news


@tool("News Fetcher")
def news_fetcher_tool(topic: str, count: int = 8) -> str:
    """Find the latest news articles published about a topic.

    Give it a topic such as 'motorcycles' or 'AI regulation' and, optionally,
    how many articles to collect, up to 20. It searches news published in the
    last day and removes syndicated repeats of the same story. The articles are
    held for the Intelligent Summarizer, so nothing needs to be copied out of
    the list it returns. Call this once.
    """
    run = record.current()
    try:
        articles = fetch_news(topic, count)
    except (FetchError, ConfigError) as exc:
        run.note_error("fetch", str(exc))
        return f"ERROR: {exc}"

    run.articles_found = len(articles)
    run.articles = articles
    if not run.topic:
        run.topic = topic

    listing = "\n".join(
        f"{i}. {article.headline} ({article.source})"
        for i, article in enumerate(articles, start=1)
    )
    return f"Found {len(articles)} articles on {topic}:\n{listing}"
