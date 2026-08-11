"""Post the digest to Slack.

Two ways in are supported because they suit different setups. A bot token plus
a channel is the Slack API proper and is what the project documents; an
incoming webhook needs no scopes and no workspace install review, which is a
much shorter path when all you want is a channel to receive messages.
"""

from __future__ import annotations

import json

import httpx

from ..config import ConfigError, optional, redact
from ..models import NewsItem

POST_MESSAGE_ENDPOINT = "https://slack.com/api/chat.postMessage"
TIMEOUT_SECONDS = 30
MAX_BLOCKS = 48


class SlackError(RuntimeError):
    """Raised when Slack refuses the message."""


def post_to_slack(
    items: list[NewsItem],
    topic: str,
    client: httpx.Client | None = None,
) -> str:
    """Send the digest and return a one line result for the crew to report."""
    if not items:
        raise SlackError("There is nothing to post.")

    token = optional("SLACK_BOT_TOKEN")
    channel = optional("SLACK_CHANNEL")
    webhook = optional("SLACK_WEBHOOK_URL")

    if not token and not webhook:
        raise ConfigError(
            "Slack is not configured. Set SLACK_BOT_TOKEN with SLACK_CHANNEL, "
            "or set SLACK_WEBHOOK_URL."
        )
    if token and not channel:
        raise ConfigError("SLACK_BOT_TOKEN is set but SLACK_CHANNEL is missing.")

    blocks = build_blocks(items, topic)
    fallback = f"{len(items)} news updates on {topic}"

    owned = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
    try:
        if token:
            _post_with_token(client, token, channel, blocks, fallback)
            where = channel
        else:
            _post_with_webhook(client, webhook, blocks, fallback)
            where = "the configured webhook channel"
    finally:
        if owned:
            client.close()

    return f"Posted {len(items)} updates on {topic} to {where}."


def build_blocks(items: list[NewsItem], topic: str) -> list[dict]:
    """Compose Block Kit blocks: headline, summary, and a link for each item.

    Slack caps a message at 50 blocks, so the list is truncated with a note
    rather than being rejected wholesale when a topic has a busy day.
    """
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Latest on {topic}"[:150]},
        }
    ]

    truncated = False
    for item in items:
        if len(blocks) + 2 > MAX_BLOCKS:
            truncated = True
            break

        lines = [f"*<{item.url}|{_escape(item.headline)}>*", _escape(item.summary)]
        for point in item.points[:3]:
            lines.append(f"  - {_escape(point)}")

        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}}
        )

        context = " · ".join(part for part in (item.source, item.published) if part)
        if context:
            blocks.append(
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": _escape(context)[:150]}],
                }
            )

    if truncated:
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": "Some items were left out of this message."}],
            }
        )

    return blocks


def _escape(text: str) -> str:
    """Slack's mrkdwn needs these three escaped, and only these three."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _post_with_token(
    client: httpx.Client, token: str, channel: str, blocks: list[dict], fallback: str
) -> None:
    try:
        response = client.post(
            POST_MESSAGE_ENDPOINT,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            content=json.dumps(
                {"channel": channel, "text": fallback, "blocks": blocks}
            ).encode("utf-8"),
        )
    except httpx.HTTPError as exc:
        raise SlackError(f"Could not reach Slack: {redact(str(exc))}") from None

    if response.status_code >= 400:
        raise SlackError(f"Slack returned status {response.status_code}.")

    try:
        body = response.json()
    except ValueError:
        raise SlackError("Slack returned something that was not JSON.") from None

    if not body.get("ok"):
        raise SlackError(_explain(str(body.get("error") or "unknown_error"), channel))


def _post_with_webhook(
    client: httpx.Client, webhook: str, blocks: list[dict], fallback: str
) -> None:
    try:
        response = client.post(webhook, json={"text": fallback, "blocks": blocks})
    except httpx.HTTPError as exc:
        raise SlackError(f"Could not reach the Slack webhook: {redact(str(exc))}") from None

    if response.status_code >= 400:
        raise SlackError(
            f"The Slack webhook returned status {response.status_code}. "
            "A 404 usually means the webhook has been revoked."
        )


def _explain(code: str, channel: str) -> str:
    """Slack's error codes are terse, and two of them are near universal."""
    hints = {
        "not_in_channel": (
            f"The bot is not a member of {channel}. Invite it with /invite @yourbot."
        ),
        "channel_not_found": (
            f"Slack cannot see {channel}. Use the channel ID, which looks like C0123ABC, "
            "and check the bot is installed in that workspace."
        ),
        "invalid_auth": "Slack rejected the token. Check SLACK_BOT_TOKEN.",
        "missing_scope": "The bot token is missing the chat:write scope.",
    }
    return hints.get(code, f"Slack refused the message: {code}.")


__all__ = ["post_to_slack", "build_blocks", "SlackError"]
