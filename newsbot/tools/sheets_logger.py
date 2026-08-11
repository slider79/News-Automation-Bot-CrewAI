"""Tool 4: SheetsLoggerTool."""

from __future__ import annotations

from crewai.tools import tool

from .. import record
from ..config import ConfigError
from ..core.sheets import SheetsError, log_to_sheets


@tool("Google Sheets Logger")
def sheets_logger_tool(topic: str = "") -> str:
    """Append the finished digest to the Google Sheet, one row per story.

    Takes only the topic, for the confirmation line. The digest itself is read
    from this run. Each row records the date, the headline, the summary and the
    source url. The header row and the tab are created on the first run. Call
    this once, after the Intelligent Summarizer.
    """
    run = record.current()

    if not run.items:
        message = "there is no digest to log yet"
        run.note_error("sheets", message)
        return f"ERROR: {message}. Run the Intelligent Summarizer first."

    try:
        result = log_to_sheets(run.items)
    except (SheetsError, ConfigError) as exc:
        run.note_error("sheets", str(exc))
        return f"ERROR: {exc}"

    subject = topic or run.topic
    result = f"{result} Topic: {subject}." if subject else result
    run.sheets_result = result
    return result
