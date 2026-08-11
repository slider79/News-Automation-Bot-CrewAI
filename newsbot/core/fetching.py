"""Fetch trending news for a topic from Serper, Google's search API by proxy.

The HTTP work lives here rather than in the CrewAI tool so it can be tested
without an agent, a model, or a network round trip.
"""

from __future__ import annotations

import time

import httpx

from ..config import ConfigError, redact, require
from ..models import Article

ENDPOINT = "https://google.serper.dev/news"
TIMEOUT_SECONDS = 30
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3


class FetchError(RuntimeError):
    """Raised when the search API cannot be reached or refuses the request."""


def fetch_news(topic: str, count: int = 8, client: httpx.Client | None = None) -> list[Article]:
    """Return the latest articles for a topic, most recent first, deduplicated.

    Raises ConfigError if the key is missing and FetchError for anything the
    service does wrong. Neither message ever contains the key: Serper takes it
    in a header, and an httpx error will happily quote the whole request.
    """
    topic = (topic or "").strip()
    if not topic:
        raise FetchError("No topic was given, so there is nothing to search for.")

    api_key = require(
        "SERPER_API_KEY",
        "Create a free key at serper.dev and set it in the environment.",
    )

    owned = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
    payload = {"q": topic, "num": max(1, min(20, count)), "tbs": "qdr:d"}

    try:
        data = _post_with_retries(client, api_key, payload)
    finally:
        if owned:
            client.close()

    results = data.get("news") or []
    if not results:
        # A day-scoped search can legitimately come back empty on a quiet topic,
        # which is worth saying plainly rather than returning an empty list that
        # looks like a bug further down the pipeline.
        raise FetchError(
            f"No news published in the last day for '{topic}'. Try a broader topic."
        )

    return _deduplicate(Article.from_dict(item) for item in results)


def _post_with_retries(client: httpx.Client, api_key: str, payload: dict) -> dict:
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    delay = 1.0

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = client.post(ENDPOINT, json=payload, headers=headers)
        except httpx.TimeoutException:
            if attempt == _MAX_ATTEMPTS:
                raise FetchError("The search API took too long to answer.") from None
            time.sleep(delay)
            delay *= 2
            continue
        except httpx.HTTPError as exc:
            raise FetchError(f"Could not reach the search API: {redact(str(exc))}") from None

        if response.status_code in _RETRY_STATUSES and attempt < _MAX_ATTEMPTS:
            time.sleep(delay)
            delay *= 2
            continue

        if response.status_code == 401 or response.status_code == 403:
            raise FetchError("The search API rejected the key. Check SERPER_API_KEY.")
        if response.status_code == 429:
            raise FetchError("The search API is rate limiting. Try again shortly.")
        if response.status_code >= 400:
            # Deliberately the status only. The body can echo the request.
            raise FetchError(f"The search API returned status {response.status_code}.")

        try:
            return response.json()
        except ValueError:
            raise FetchError("The search API returned something that was not JSON.") from None

    raise FetchError("The search API did not answer after several attempts.")


def _normalise(headline: str) -> str:
    return "".join(ch for ch in headline.lower() if ch.isalnum() or ch.isspace()).strip()


def _deduplicate(articles) -> list[Article]:
    """Drop repeats. Syndicated stories appear many times under one headline."""
    seen_urls: set[str] = set()
    seen_headlines: set[str] = set()
    unique: list[Article] = []

    for article in articles:
        if not article.headline or not article.url:
            continue
        key = _normalise(article.headline)
        if article.url in seen_urls or key in seen_headlines:
            continue
        seen_urls.add(article.url)
        seen_headlines.add(key)
        unique.append(article)

    return unique


__all__ = ["fetch_news", "FetchError", "ConfigError"]
