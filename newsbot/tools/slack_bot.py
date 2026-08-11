"""Tool 3: SlackBotTool."""

from __future__ import annotations

from crewai.tools import tool

from .. import record
from ..config import ConfigError
from ..core.slack import SlackError, post_to_slack


@tool("Slack Bot")
def slack_bot_tool(topic: str = "") -> str:
    """Post the finished digest to the Slack channel.

    Takes only the topic the digest is about, and reads the digest itself from
    this run, so there is nothing to paste in. Each story is posted as a
    headline linked to its source, the summary underneath, and the key points
    as bullets. Call this once, after the Intelligent Summarizer.
    """
    run = record.current()

    if not run.items:
        message = "there is no digest to post yet"
        run.note_error("slack", message)
        return f"ERROR: {message}. Run the Intelligent Summarizer first."

    try:
        result = post_to_slack(run.items, topic or run.topic)
    except (SlackError, ConfigError) as exc:
        run.note_error("slack", str(exc))
        return f"ERROR: {exc}"

    run.slack_result = result
    return result
