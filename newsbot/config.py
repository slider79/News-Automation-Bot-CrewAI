"""Environment configuration, in one place so no other module reads os.environ.

Every credential is optional at import time. A tool that needs one raises a
plain, quiet error when it is actually used, which keeps the crew runnable with
only some integrations configured: you can fetch and summarise without Slack,
or post to Slack without a spreadsheet.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_TOPIC = "motorcycles"
DEFAULT_ARTICLE_COUNT = 8
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"


class ConfigError(RuntimeError):
    """Raised when a tool is used without the credential it needs."""


def _clean(name: str) -> str:
    """Read a variable, tolerating the BOM and quotes that .env files pick up."""
    raw = os.environ.get(name) or os.environ.get(f"﻿{name}") or ""
    return raw.strip().strip('"').strip("'").lstrip("﻿")


def require(name: str, hint: str) -> str:
    value = _clean(name)
    if not value:
        raise ConfigError(f"{name} is not set. {hint}")
    return value


def optional(name: str, default: str = "") -> str:
    return _clean(name) or default


@dataclass(frozen=True)
class Settings:
    """A snapshot of the environment, read once per run."""

    topic: str = DEFAULT_TOPIC
    article_count: int = DEFAULT_ARTICLE_COUNT
    groq_model: str = DEFAULT_GROQ_MODEL

    @classmethod
    def load(cls, topic: str | None = None) -> "Settings":
        count = optional("NEWS_ARTICLE_COUNT", str(DEFAULT_ARTICLE_COUNT))
        try:
            article_count = max(1, min(20, int(count)))
        except ValueError:
            article_count = DEFAULT_ARTICLE_COUNT

        chosen = (topic or optional("NEWS_TOPIC") or DEFAULT_TOPIC).strip()
        return cls(
            topic=chosen or DEFAULT_TOPIC,
            article_count=article_count,
            groq_model=optional("GROQ_MODEL", DEFAULT_GROQ_MODEL),
        )


def redact(text: str) -> str:
    """Strip anything that looks like a credential out of a message.

    Error text from HTTP clients often quotes the request, and a request can
    carry a key in a header or a query string. Nothing this project logs or
    returns to the browser is allowed to leak one.
    """
    if not text:
        return text

    secrets = [
        _clean(name)
        for name in (
            "SERPER_API_KEY",
            "GROQ_API_KEY",
            "SLACK_BOT_TOKEN",
            "SLACK_WEBHOOK_URL",
            "GOOGLE_SERVICE_ACCOUNT_JSON",
            "GITHUB_TOKEN",
            "APP_SECRET",
        )
    ]
    for secret in secrets:
        if secret and len(secret) > 6:
            text = text.replace(secret, "[redacted]")
    return text
