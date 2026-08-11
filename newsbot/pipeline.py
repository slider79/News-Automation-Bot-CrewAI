"""Run the whole thing once and report what happened.

Two ways to run are provided, and the difference matters. `run_crew` is the
project: three CrewAI agents decide what to call and in what order. `run_direct`
calls the same four tools in a fixed order with no model orchestrating them,
which is how you check that Serper, Groq, Slack and Sheets are all wired up
correctly without spending agent turns finding out.

Both build their report from the run record, not from what the crew says it
did, so the numbers in the report are the numbers that actually happened.
"""

from __future__ import annotations

import time

from . import record
from .config import ConfigError, Settings
from .core.fetching import FetchError, fetch_news
from .core.sheets import SheetsError, log_to_sheets
from .core.slack import SlackError, post_to_slack
from .core.summarising import SummariseError, summarise_articles


def run_crew(topic: str | None = None, verbose: bool = True) -> dict:
    """Run the CrewAI crew end to end and return a report dictionary."""
    from .crew import build_crew

    settings = Settings.load(topic)
    run = record.start(settings.topic)
    started = time.monotonic()

    summary_line = ""
    try:
        crew = build_crew(verbose=verbose)
        result = crew.kickoff(
            inputs={"topic": settings.topic, "count": settings.article_count}
        )
        summary_line = str(result).strip()
    except ConfigError as exc:
        run.note_error("setup", str(exc))
    except Exception as exc:  # a crew can fail in as many ways as it has steps
        run.note_error("crew", f"{type(exc).__name__}: {exc}")

    return _report(run, started, mode="crew", crew_summary=summary_line)


def run_direct(topic: str | None = None) -> dict:
    """Run the four tools in order without the agents. Same report shape."""
    settings = Settings.load(topic)
    run = record.start(settings.topic)
    started = time.monotonic()

    try:
        articles = fetch_news(settings.topic, settings.article_count)
        run.articles_found = len(articles)
        run.articles = articles

        items = summarise_articles(articles, model=settings.groq_model)
        run.items = items
    except (FetchError, SummariseError, ConfigError) as exc:
        run.note_error("pipeline", str(exc))
        return _report(run, started, mode="direct")

    # Delivery is attempted independently: a missing spreadsheet should not stop
    # the digest reaching Slack, and a Slack outage should not lose the record.
    try:
        run.slack_result = post_to_slack(items, settings.topic)
    except (SlackError, ConfigError) as exc:
        run.note_error("slack", str(exc))

    try:
        run.sheets_result = log_to_sheets(items)
    except (SheetsError, ConfigError) as exc:
        run.note_error("sheets", str(exc))

    return _report(run, started, mode="direct")


def _report(run, started: float, mode: str, crew_summary: str = "") -> dict:
    report = run.to_dict()
    report["mode"] = mode
    report["seconds"] = round(time.monotonic() - started, 1)
    report["item_count"] = len(run.items)
    report["ok"] = bool(run.items) and not run.errors
    if crew_summary:
        report["crew_summary"] = crew_summary
    return report


def format_report(report: dict) -> str:
    """A short, readable version for a terminal or a workflow log."""
    lines = [
        f"Topic:     {report.get('topic') or 'unset'}",
        f"Mode:      {report.get('mode')}",
        f"Articles:  {report.get('articles_found', 0)} found, "
        f"{report.get('item_count', 0)} after summarising",
        f"Duration:  {report.get('seconds', 0)}s",
    ]

    if report.get("slack_result"):
        lines.append(f"Slack:     {report['slack_result']}")
    if report.get("sheets_result"):
        lines.append(f"Sheets:    {report['sheets_result']}")

    for warning in report.get("warnings", []):
        lines.append(f"Note:      {warning}")
    for error in report.get("errors", []):
        lines.append(f"Problem:   {error}")

    for index, item in enumerate(report.get("items", []), start=1):
        lines.append(f"  {index}. {item['headline']}")
        lines.append(f"     {item['url']}")

    return "\n".join(lines)


__all__ = ["run_crew", "run_direct", "format_report"]
