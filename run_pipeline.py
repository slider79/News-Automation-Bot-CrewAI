"""Command line entry point. This is what the GitHub Actions workflow runs.

    python run_pipeline.py                      the default topic
    python run_pipeline.py --topic "AI chips"   a topic of your own
    python run_pipeline.py --direct             the tools in order, no agents

The exit code is what the workflow reports on: zero when the digest was
produced and delivered, one when anything in the run failed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from newsbot.config import DEFAULT_TOPIC
from newsbot.pipeline import format_report, run_crew, run_direct

REPORT_PATH = Path("run-report.json")


def _use_utf8_output() -> None:
    """Stop a Windows console from breaking on CrewAI's emoji.

    The default code page there is cp1252, and CrewAI's progress output
    contains characters it cannot encode, which raises mid-run. Linux runners
    are already UTF-8, so this is a no-op in Actions.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _load_dotenv() -> None:
    """Read a local .env if one exists, without adding a dependency for it.

    Actions supplies real environment variables, so this only matters when
    running by hand. Existing variables win, so a .env never overrides a shell.
    """
    env_file = Path(__file__).resolve().parent / ".env"
    if not env_file.exists():
        return

    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _preflight() -> None:
    """Say which credentials are present before spending time on a run.

    Booleans only, never a value. When the only way to test this is a workflow
    run, knowing at second three that Slack is unconfigured beats finding out
    at the end of an agent transcript.
    """
    groups = {
        "search (Serper)": ["SERPER_API_KEY"],
        "summarising (Groq)": ["GROQ_API_KEY"],
        "Slack": ["SLACK_BOT_TOKEN", "SLACK_WEBHOOK_URL"],
        "Google Sheets": ["GOOGLE_SHEETS_ID"],
        "Sheets key": ["GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_SERVICE_ACCOUNT_FILE"],
    }

    print("Configuration:")
    for label, names in groups.items():
        present = [name for name in names if (os.environ.get(name) or "").strip()]
        state = f"set ({', '.join(present)})" if present else "not set"
        print(f"  {label:22} {state}")

    if os.environ.get("SLACK_BOT_TOKEN") and not os.environ.get("SLACK_CHANNEL"):
        print("  note: SLACK_BOT_TOKEN is set but SLACK_CHANNEL is missing")
    print()


def _write_step_summary(report: dict) -> None:
    """Put the digest on the workflow's summary page, where it is readable."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return

    lines = [
        f"## News digest: {report.get('topic')}",
        "",
        f"{report.get('articles_found', 0)} articles found, "
        f"{report.get('item_count', 0)} stories after summarising, "
        f"in {report.get('seconds', 0)}s.",
        "",
    ]

    for item in report.get("items", []):
        lines.append(f"**[{item['headline']}]({item['url']})**")
        lines.append("")
        lines.append(item["summary"])
        lines.append("")

    for key in ("slack_result", "sheets_result"):
        if report.get(key):
            lines.append(f"- {report[key]}")

    for error in report.get("errors", []):
        lines.append(f"- Problem: {error}")

    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the news pipeline once.")
    parser.add_argument(
        "--topic",
        default="",
        help=f"What to search for. Defaults to {DEFAULT_TOPIC}.",
    )
    parser.add_argument(
        "--direct",
        action="store_true",
        help="Call the tools in order without the agents. Useful for checking credentials.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print the crew's step by step reasoning.",
    )
    args = parser.parse_args(argv)

    _use_utf8_output()
    _load_dotenv()
    _preflight()

    topic = args.topic.strip() or None
    report = run_direct(topic) if args.direct else run_crew(topic, verbose=not args.quiet)

    print()
    print(format_report(report))

    try:
        REPORT_PATH.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass

    _write_step_summary(report)

    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
