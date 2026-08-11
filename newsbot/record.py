"""A ground truth record of what the tools actually did during a run.

A crew reports on itself in prose, which is fine for a human reading the log and
useless for anything that has to be stored or displayed. The tools write what
really happened here as they go, so the run report is built from facts rather
than from the model's account of them.

This is deliberately one record per process, not one per thread. CrewAI is free
to call a tool from a worker thread, and a thread local would quietly lose
everything those calls recorded. A run is a single pipeline invocation, so a
module level record with a lock around it is both simpler and correct.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from .models import Article, NewsItem


@dataclass
class RunRecord:
    topic: str = ""
    articles_found: int = 0
    articles: list[Article] = field(default_factory=list)
    items: list[NewsItem] = field(default_factory=list)
    slack_result: str = ""
    sheets_result: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def note_warning(self, stage: str, message: str) -> None:
        with _lock:
            entry = f"{stage}: {message}"
            if entry not in self.warnings:
                self.warnings.append(entry)

    def note_error(self, stage: str, message: str) -> None:
        with _lock:
            entry = f"{stage}: {message}"
            if entry not in self.errors:
                self.errors.append(entry)

    def to_dict(self) -> dict:
        return {
            "topic": self.topic,
            "articles_found": self.articles_found,
            "items": [item.to_dict() for item in self.items],
            "slack_result": self.slack_result,
            "sheets_result": self.sheets_result,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


_lock = threading.Lock()
_record = RunRecord()


def start(topic: str) -> RunRecord:
    """Begin a new record, replacing any previous one."""
    global _record
    with _lock:
        _record = RunRecord(topic=topic)
    return _record


def current() -> RunRecord:
    return _record


def clear() -> None:
    start("")


__all__ = ["RunRecord", "start", "current", "clear"]
