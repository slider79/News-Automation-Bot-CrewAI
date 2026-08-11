"""Turn fetched articles into short, structured summaries with Groq.

One request covers the whole batch rather than one per article. That is cheaper,
and it is the only way the model can see the set as a whole, which is what
lets it merge two reports of the same story instead of summarising both.
"""

from __future__ import annotations

import json
import time

import httpx

from ..config import DEFAULT_GROQ_MODEL, optional, redact, require
from ..models import Article, NewsItem

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
TIMEOUT_SECONDS = 90
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3

SYSTEM_PROMPT = """You are a news editor. You are given a JSON list of articles.

Return a JSON object of the form {"items": [...]} where each item has:
  headline  a clear, factual headline of at most 90 characters
  summary   two or three sentences, plain and specific, no marketing language
  points    one to three short bullet strings, the facts that matter
  url       the source url, copied exactly from the input
  source    the publication name, copied from the input
  published the date string, copied from the input

Rules:
  Merge articles that cover the same story into one item, keeping the most
  informative source url.
  Drop anything that is an advertisement, a listicle with no news in it, or a
  duplicate you have already covered.
  Never invent a fact, a number, or a url. If the snippet does not say it, do
  not write it.
  Order the items by how much they matter, most important first.
  Return only the JSON object, with no commentary around it."""


class SummariseError(RuntimeError):
    """Raised when the model cannot be reached or returns nothing usable."""


def summarise_articles(
    articles: list[Article],
    model: str | None = None,
    client: httpx.Client | None = None,
) -> list[NewsItem]:
    """Summarise and deduplicate a batch of articles into news items."""
    if not articles:
        raise SummariseError("There are no articles to summarise.")

    api_key = require(
        "GROQ_API_KEY",
        "Create a free key at console.groq.com and set it in the environment.",
    )
    model = model or optional("GROQ_MODEL", DEFAULT_GROQ_MODEL)

    payload = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    [article.to_dict() for article in articles], ensure_ascii=False
                ),
            },
        ],
    }

    owned = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = _post_with_retries(client, payload, headers)
    finally:
        if owned:
            client.close()

    if response.status_code == 401:
        raise SummariseError("The model rejected the key. Check GROQ_API_KEY.")
    if response.status_code == 429:
        raise SummariseError(
            "The model is rate limiting and did not recover. Try again in a minute."
        )
    if response.status_code >= 400:
        raise SummariseError(f"The model returned status {response.status_code}.")

    items = _parse(response, articles)
    if not items:
        raise SummariseError("The model returned no usable summaries.")
    return items


def _post_with_retries(client, payload: dict, headers: dict) -> httpx.Response:
    """Send the request, waiting out a rate limit rather than failing on it.

    Groq's free tier limits tokens per minute, and a digest is one large
    request, so a busy minute is normal rather than exceptional. This matters
    more than a retry usually would: when the tool failed here in a live run,
    the agent above it did not simply report the failure, it invented the news
    it could not summarise. Recovering quietly is the better outcome.
    """
    delay = 2.0
    response = None

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = client.post(ENDPOINT, json=payload, headers=headers)
        except httpx.TimeoutException:
            if attempt == _MAX_ATTEMPTS:
                raise SummariseError("The model took too long to answer.") from None
            time.sleep(delay)
            delay *= 2
            continue
        except httpx.HTTPError as exc:
            raise SummariseError(f"Could not reach the model: {redact(str(exc))}") from None

        if response.status_code not in _RETRY_STATUSES or attempt == _MAX_ATTEMPTS:
            return response

        time.sleep(_wait_for(response, delay))
        delay *= 2

    return response


def _wait_for(response: httpx.Response, fallback: float) -> float:
    """Respect Retry-After when the service sends one, within reason."""
    header = response.headers.get("retry-after", "")
    try:
        return max(fallback, min(float(header), 30.0))
    except (TypeError, ValueError):
        return fallback


def _parse(response: httpx.Response, articles: list[Article]) -> list[NewsItem]:
    """Read the model's JSON, then repair what it got wrong about the sources.

    The one thing that must not be trusted is the url. Models paraphrase them,
    and a summary pointing at a url that does not exist is worse than no
    summary, so any url that was not in the input is mapped back by headline.
    """
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError):
        raise SummariseError("The model's reply was not in the expected shape.") from None

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        raise SummariseError("The model did not return valid JSON.") from None

    raw_items = parsed.get("items") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_items, list):
        return []

    known_urls = {article.url for article in articles}
    by_headline = {_key(article.headline): article for article in articles}

    items: list[NewsItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        item = NewsItem.from_dict(raw)
        if not item.headline or not item.summary:
            continue
        if item.url not in known_urls:
            match = by_headline.get(_key(item.headline))
            if match is None:
                continue
            item.url = match.url
            item.source = item.source or match.source
            item.published = item.published or match.published
        items.append(item)

    return items


def _key(headline: str) -> str:
    return "".join(ch for ch in headline.lower() if ch.isalnum())[:60]


__all__ = ["summarise_articles", "SummariseError"]
