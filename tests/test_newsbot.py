"""Offline checks for the pipeline. No network, no model, no credentials.

Run with:  python tests/test_newsbot.py

Every outbound call is faked, so these cover the parts that are easy to get
quietly wrong: what gets sent to each service, what is done with what comes
back, how a hallucinated url is caught, and what a user is told when a
credential is missing.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from newsbot.config import ConfigError, Settings, redact  # noqa: E402
from newsbot.core.fetching import FetchError, fetch_news  # noqa: E402
from newsbot.core.sheets import HEADER, SheetsError, log_to_sheets  # noqa: E402
from newsbot.core.slack import SlackError, build_blocks, post_to_slack  # noqa: E402
from newsbot.core.summarising import SummariseError, summarise_articles  # noqa: E402
from newsbot.models import Article, NewsItem  # noqa: E402

failures: list[str] = []


def check(cond: bool, label: str) -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {label}")
    if not cond:
        failures.append(label)


def response(status: int = 200, payload: dict | None = None, text: str = "") -> httpx.Response:
    request = httpx.Request("POST", "https://example.test/")
    if payload is not None:
        return httpx.Response(status_code=status, json=payload, request=request)
    return httpx.Response(status_code=status, text=text, request=request)


class FakeClient:
    """Stands in for httpx.Client and records what it was asked to send."""

    def __init__(self, responses=None, raises=None):
        self.calls: list[dict] = []
        self._responses = list(responses or [])
        self._raises = list(raises or [])

    def _next(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self._raises:
            exc = self._raises.pop(0)
            if exc is not None:
                raise exc
        if not self._responses:
            return response(200, {})
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]

    def post(self, url, **kwargs):
        return self._next(url, **kwargs)

    def get(self, url, **kwargs):
        return self._next(url, **kwargs)

    def close(self):
        pass


def with_env(**values):
    """Set environment variables for one test, restoring them afterwards."""

    class Scope:
        def __enter__(self):
            self.previous = {k: os.environ.get(k) for k in values}
            for key, value in values.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        def __exit__(self, *_):
            for key, value in self.previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    return Scope()


SERPER_PAYLOAD = {
    "news": [
        {
            "title": "Ducati unveils a new V4",
            "link": "https://example.test/ducati",
            "source": "Cycle World",
            "date": "2 hours ago",
            "snippet": "The engine is lighter.",
        },
        {
            "title": "Ducati Unveils a New V4!",
            "link": "https://other.test/ducati-copy",
            "source": "Syndicated Wire",
            "date": "1 hour ago",
            "snippet": "The engine is lighter.",
        },
        {
            "title": "Honda recalls 2000 bikes",
            "link": "https://example.test/honda",
            "source": "Reuters",
            "date": "5 hours ago",
            "snippet": "A brake fault was found.",
        },
    ]
}


# ---- fetching --------------------------------------------------------------


def test_fetch_sends_the_right_search():
    print("\nThe search asks for recent news on the topic")
    with with_env(SERPER_API_KEY="test-key"):
        client = FakeClient([response(200, SERPER_PAYLOAD)])
        fetch_news("motorcycles", count=8, client=client)

    call = client.calls[0]
    check(call["url"].endswith("/news"), "it hits the news endpoint, not web search")
    check(call["json"]["q"] == "motorcycles", "the topic is the query")
    check(call["json"]["num"] == 8, "the requested count is passed")
    check(call["json"].get("tbs") == "qdr:d", "results are limited to the last day")
    check(call["headers"]["X-API-KEY"] == "test-key", "the key goes in the header")


def test_fetch_deduplicates():
    print("\nThe same story from two wires becomes one article")
    with with_env(SERPER_API_KEY="test-key"):
        articles = fetch_news("motorcycles", client=FakeClient([response(200, SERPER_PAYLOAD)]))

    check(len(articles) == 2, "the syndicated copy is dropped")
    check(articles[0].headline == "Ducati unveils a new V4", "the first source is kept")
    check(articles[0].source == "Cycle World", "its publication is kept")


def test_fetch_without_a_key_says_so():
    print("\nA missing key is explained rather than thrown as a stack trace")
    with with_env(SERPER_API_KEY=None):
        try:
            fetch_news("motorcycles", client=FakeClient())
            check(False, "should raise")
        except ConfigError as exc:
            check("SERPER_API_KEY" in str(exc), "it names the variable")
            check("serper.dev" in str(exc), "it says where to get one")


def test_fetch_errors_never_quote_the_key():
    print("\nAn API error reports the status only, never the request")
    with with_env(SERPER_API_KEY="super-secret-value"):
        client = FakeClient([response(500, text="failed with key super-secret-value")])
        try:
            fetch_news("motorcycles", client=client)
            check(False, "should raise")
        except FetchError as exc:
            check("super-secret-value" not in str(exc), "the key is not in the message")
            check("500" in str(exc), "the status is reported")

    with with_env(SERPER_API_KEY="test-key"):
        try:
            fetch_news("motorcycles", client=FakeClient([response(401)]))
            check(False, "should raise")
        except FetchError as exc:
            check("SERPER_API_KEY" in str(exc), "a 401 points at the key")


def test_fetch_empty_is_explained():
    print("\nA topic with no news today gets a sentence, not an empty list")
    with with_env(SERPER_API_KEY="test-key"):
        try:
            fetch_news("a topic nobody wrote about", client=FakeClient([response(200, {"news": []})]))
            check(False, "should raise")
        except FetchError as exc:
            check("broader topic" in str(exc), "it suggests what to do")


# ---- summarising -----------------------------------------------------------


def groq_reply(items: list[dict]) -> httpx.Response:
    return response(
        200,
        {"choices": [{"message": {"content": json.dumps({"items": items})}}]},
    )


def two_articles() -> list[Article]:
    return [
        Article("Ducati unveils a new V4", "https://example.test/ducati", "Cycle World"),
        Article("Honda recalls 2000 bikes", "https://example.test/honda", "Reuters"),
    ]


def test_summarise_returns_items():
    print("\nSummaries come back structured, with their sources intact")
    with with_env(GROQ_API_KEY="test-key"):
        client = FakeClient(
            [
                groq_reply(
                    [
                        {
                            "headline": "Ducati unveils a new V4",
                            "summary": "It is lighter than the last one.",
                            "points": ["Lighter engine"],
                            "url": "https://example.test/ducati",
                            "source": "Cycle World",
                        }
                    ]
                )
            ]
        )
        items = summarise_articles(two_articles(), client=client)

    check(len(items) == 1, "the item is returned")
    check(items[0].url == "https://example.test/ducati", "the url survives")
    check(items[0].points == ["Lighter engine"], "the key points survive")

    sent = client.calls[0]["json"]
    check(sent["response_format"] == {"type": "json_object"}, "JSON mode is requested")
    check(len(sent["messages"]) == 2, "one system prompt and one batch of articles")
    check(
        "Ducati" in sent["messages"][1]["content"],
        "every article goes in a single request, not one call each",
    )


def test_summarise_repairs_an_invented_url():
    print("\nA url the model invented is replaced with the real one")
    with with_env(GROQ_API_KEY="test-key"):
        client = FakeClient(
            [
                groq_reply(
                    [
                        {
                            "headline": "Ducati unveils a new V4",
                            "summary": "Lighter.",
                            "url": "https://example.test/made-up-by-the-model",
                        },
                        {
                            "headline": "A story that was never fetched",
                            "summary": "Invented entirely.",
                            "url": "https://example.test/nonsense",
                        },
                    ]
                )
            ]
        )
        items = summarise_articles(two_articles(), client=client)

    check(len(items) == 1, "the wholly invented story is dropped")
    check(items[0].url == "https://example.test/ducati", "the real url is restored by headline")


def test_summarise_rejects_bad_json():
    print("\nA reply that is not JSON is reported plainly")
    with with_env(GROQ_API_KEY="test-key"):
        client = FakeClient([response(200, {"choices": [{"message": {"content": "sorry!"}}]})])
        try:
            summarise_articles(two_articles(), client=client)
            check(False, "should raise")
        except SummariseError as exc:
            check("valid JSON" in str(exc), "it says what was wrong")


# ---- slack -----------------------------------------------------------------


def one_item() -> list[NewsItem]:
    return [
        NewsItem(
            headline="Ducati unveils a new V4",
            summary="It is lighter than the last one.",
            url="https://example.test/ducati",
            source="Cycle World",
            published="2 hours ago",
            points=["Lighter engine", "On sale in June"],
        )
    ]


def test_slack_blocks_carry_headline_summary_and_link():
    print("\nEach Slack post is a linked headline, a summary and the points")
    blocks = build_blocks(one_item(), "motorcycles")
    text = blocks[1]["text"]["text"]

    check(blocks[0]["type"] == "header", "the digest has a header")
    check("motorcycles" in blocks[0]["text"]["text"], "the header names the topic")
    check("<https://example.test/ducati|" in text, "the headline links to the source")
    check("It is lighter than the last one." in text, "the summary is there")
    check("Lighter engine" in text, "the key points are there")
    check(blocks[2]["type"] == "context", "the publication is in a context line")


def test_slack_escapes_markup():
    print("\nAngle brackets in a headline cannot break the link syntax")
    item = NewsItem(headline="Ducati <b> & Honda", summary="x", url="https://example.test/a")
    text = build_blocks([item], "bikes")[1]["text"]["text"]
    check("&lt;b&gt;" in text, "angle brackets are escaped")
    check("&amp;" in text, "ampersands are escaped")


def test_slack_truncates_long_digests():
    print("\nA busy day does not produce a message Slack will reject")
    many = [
        NewsItem(headline=f"Story {i}", summary="x", url=f"https://example.test/{i}", source="S")
        for i in range(40)
    ]
    blocks = build_blocks(many, "bikes")
    check(len(blocks) <= 50, "the block limit is respected")
    check("left out" in json.dumps(blocks), "and the reader is told some were dropped")


def test_slack_needs_configuration():
    print("\nWithout a token or a webhook, Slack says which to set")
    with with_env(SLACK_BOT_TOKEN=None, SLACK_WEBHOOK_URL=None, SLACK_CHANNEL=None):
        try:
            post_to_slack(one_item(), "bikes", client=FakeClient())
            check(False, "should raise")
        except ConfigError as exc:
            check("SLACK_BOT_TOKEN" in str(exc) and "SLACK_WEBHOOK_URL" in str(exc), "both are named")


def test_slack_explains_not_in_channel():
    print("\nSlack's terser refusals are translated into instructions")
    with with_env(SLACK_BOT_TOKEN="xoxb-test", SLACK_CHANNEL="#news", SLACK_WEBHOOK_URL=None):
        client = FakeClient([response(200, {"ok": False, "error": "not_in_channel"})])
        try:
            post_to_slack(one_item(), "bikes", client=client)
            check(False, "should raise")
        except SlackError as exc:
            check("/invite" in str(exc), "it says to invite the bot")


def test_slack_uses_the_webhook_when_there_is_no_token():
    print("\nA webhook alone is enough to post")
    with with_env(SLACK_BOT_TOKEN=None, SLACK_CHANNEL=None, SLACK_WEBHOOK_URL="https://hooks.test/x"):
        client = FakeClient([response(200, text="ok")])
        result = post_to_slack(one_item(), "bikes", client=client)

    check(client.calls[0]["url"] == "https://hooks.test/x", "the webhook is called")
    check("Posted 1" in result, "the result says what was sent")


# ---- sheets ----------------------------------------------------------------


class FakeSession:
    """Stands in for an authorised Google session."""

    def __init__(self, get_response=None, post_response=None):
        self.calls: list[dict] = []
        self._get = get_response or response(200, {})
        self._post = post_response or response(200, {})

    def get(self, url, **kwargs):
        self.calls.append({"method": "GET", "url": url, **kwargs})
        return self._get

    def post(self, url, **kwargs):
        self.calls.append({"method": "POST", "url": url, **kwargs})
        return self._post

    def put(self, url, **kwargs):
        self.calls.append({"method": "PUT", "url": url, **kwargs})
        return response(200, {})


def test_sheets_writes_a_header_then_the_rows():
    print("\nA fresh sheet gets a header row before any data")
    with with_env(GOOGLE_SHEETS_ID="sheet-123", GOOGLE_SHEETS_TAB="News"):
        session = FakeSession(get_response=response(200, {}))
        result = log_to_sheets(one_item(), session=session)

    methods = [call["method"] for call in session.calls]
    check(methods == ["GET", "PUT", "POST"], "it checks, writes the header, then appends")
    check(session.calls[1]["json"]["values"] == [HEADER], "the header is Date, Headline, Summary, Source URL")

    row = session.calls[2]["json"]["values"][0]
    check(len(row) == 4, "each row has the four fields")
    check(row[1] == "Ducati unveils a new V4", "the headline is in column B")
    check(row[3] == "https://example.test/ducati", "the source url is in column D")
    check("UTC" in row[0], "the date is stamped and unambiguous")
    check("Logged 1 rows" in result, "the result says how many rows went in")


def test_sheets_skips_the_header_when_present():
    print("\nA sheet that already has a header is not given another")
    with with_env(GOOGLE_SHEETS_ID="sheet-123"):
        session = FakeSession(get_response=response(200, {"values": [HEADER]}))
        log_to_sheets(one_item(), session=session)

    check([c["method"] for c in session.calls] == ["GET", "POST"], "it goes straight to appending")


def test_sheets_key_can_come_from_a_file_or_the_variable():
    print("\nThe service account key loads from a file path or from the variable")
    from newsbot.core.sheets import _key_material

    key = {"client_email": "bot@project.iam.gserviceaccount.com", "private_key": "x"}

    with with_env(GOOGLE_SERVICE_ACCOUNT_FILE=None, GOOGLE_SERVICE_ACCOUNT_JSON=json.dumps(key)):
        check(_key_material()["client_email"] == key["client_email"], "the variable works")

    path = ROOT / "tests" / "_tmp_key.json"
    path.write_text(json.dumps(key, indent=2), encoding="utf-8")
    try:
        with with_env(GOOGLE_SERVICE_ACCOUNT_FILE=str(path), GOOGLE_SERVICE_ACCOUNT_JSON=None):
            check(_key_material()["client_email"] == key["client_email"], "a file path works")
            check(True, "and a pretty printed file with newlines is fine that way")
    finally:
        path.unlink(missing_ok=True)

    # The failure this exists to explain: a .env is read a line at a time, so a
    # multi line key pasted into one arrives cut off at the opening brace.
    with with_env(GOOGLE_SERVICE_ACCOUNT_FILE=None, GOOGLE_SERVICE_ACCOUNT_JSON="{"):
        try:
            _key_material()
            check(False, "should raise")
        except ConfigError as exc:
            check("truncated" in str(exc), "a truncated key is named as truncated")
            check("one line" in str(exc), "and the fix is given")

    with with_env(GOOGLE_SERVICE_ACCOUNT_FILE=None, GOOGLE_SERVICE_ACCOUNT_JSON='{"web": {}}'):
        try:
            _key_material()
            check(False, "should raise")
        except ConfigError as exc:
            check("not a service account key" in str(exc), "the wrong JSON file is caught")


def test_sheets_explains_a_permission_error():
    print("\nThe most common Sheets failure is sharing, so it is named")
    with with_env(GOOGLE_SHEETS_ID="sheet-123"):
        session = FakeSession(get_response=response(403, {}))
        try:
            log_to_sheets(one_item(), session=session)
            check(False, "should raise")
        except SheetsError as exc:
            check("client_email" in str(exc), "it says to share the sheet with the service account")


# ---- parsing between agents ------------------------------------------------


def test_an_agent_cannot_supply_the_news():
    """The most important check here, and the one a real run made necessary.

    In an end to end run the summariser hit a rate limit, and the editor agent
    filled the gap by writing eight motorcycle stories of its own with urls that
    did not exist, then passed them in as the articles to summarise. Confident,
    sourced, entirely invented news would have reached Slack and the spreadsheet.

    The fix was to stop asking agents to carry the payload at all, so what is
    checked here is the shape of the tools: no tool accepts news as an argument,
    and every tool refuses to act when the run holds nothing real.
    """
    print("\nNo tool will accept the news as an argument, so none can be invented")
    try:
        from newsbot import record
        from newsbot.tools import (
            news_fetcher_tool,
            sheets_logger_tool,
            slack_bot_tool,
            summarizer_tool,
        )
    except ModuleNotFoundError as exc:
        print(f"  SKIP  crewai is not installed here ({exc.name})")
        return

    def parameters(tool) -> set[str]:
        schema = tool.args_schema.model_json_schema()
        return set(schema.get("properties", {}))

    check(parameters(summarizer_tool) == {"topic"}, "the summariser takes only a topic")
    check(parameters(sheets_logger_tool) == {"topic"}, "the sheets logger takes only a topic")
    check(parameters(slack_bot_tool) == {"topic"}, "the Slack tool takes only a topic")
    check(parameters(news_fetcher_tool) == {"topic", "count"}, "only the fetcher takes a query")

    for tool in (news_fetcher_tool, summarizer_tool, slack_bot_tool, sheets_logger_tool):
        schema = tool.args_schema.model_json_schema()
        properties = schema.get("properties", {})

        # Every parameter is a scalar. Declaring a string and being sent a JSON
        # array is what made Groq reject a whole run with a 400.
        check(
            all(field.get("type") in ("string", "integer") for field in properties.values()),
            f"{tool.name} takes only scalars, never a list or an object",
        )
        # And there is at least one. CrewAI emits `required` with no
        # `properties` for a tool with no arguments, which Groq rejects as an
        # invalid schema before the model ever sees it.
        check(bool(properties), f"{tool.name} declares at least one parameter")

    # With an empty run, the delivery tools refuse rather than inventing work.
    record.start("motorcycles")
    check("ERROR" in summarizer_tool.run(topic="bikes"), "the summariser refuses without articles")
    check("ERROR" in slack_bot_tool.run(topic="bikes"), "Slack refuses without a digest")
    check("ERROR" in sheets_logger_tool.run(topic="bikes"), "Sheets refuses without a digest")
    check(len(record.current().errors) == 3, "and each refusal is recorded")


def test_settings_default_to_motorcycles():
    print("\nWith nothing set, the topic is motorcycles")
    with with_env(NEWS_TOPIC=None, NEWS_ARTICLE_COUNT=None):
        check(Settings.load().topic == "motorcycles", "the default topic")
        check(Settings.load("  ").topic == "motorcycles", "blank input falls back to it")
        check(Settings.load("AI chips").topic == "AI chips", "a given topic is used")

    with with_env(NEWS_TOPIC="crypto"):
        check(Settings.load().topic == "crypto", "the environment can set it")
        check(Settings.load("finance").topic == "finance", "an argument beats the environment")

    with with_env(NEWS_ARTICLE_COUNT="500"):
        check(Settings.load().article_count == 20, "an absurd count is clamped")


def test_redaction():
    print("\nAnything that looks like a credential is scrubbed from a message")
    with with_env(GROQ_API_KEY="gsk_abcdef123456"):
        check("gsk_abcdef123456" not in redact("failed: gsk_abcdef123456"), "the key is removed")
        check("[redacted]" in redact("failed: gsk_abcdef123456"), "and marked as removed")


# ---- the web app -----------------------------------------------------------


def test_debug_endpoint_leaks_no_credentials():
    """A public endpoint that echoed platform headers gave away a real token.

    The first version returned every x-vercel-* header. On Vercel that set
    includes x-vercel-oidc-token, a signed JWT identifying the project, which
    was then served to anyone who asked for it.
    """
    print("\nThe debug endpoint reports routing only, never a credential")
    sys.path.insert(0, str(ROOT / "api"))
    import index
    from fastapi.testclient import TestClient

    client = TestClient(index.app)
    response = client.get(
        "/api/index?action=debug",
        headers={
            "x-vercel-id": "bom1::abc",
            "x-vercel-oidc-token": "eyJhbGciOiJSUzI1NiJ9.SECRET_TOKEN_VALUE",
            "x-vercel-proxy-signature": "Bearer SECRET_SIGNATURE_VALUE",
            "x-vercel-internal-intra-session": "SECRET_SESSION_VALUE",
        },
    )
    body = response.text

    check(response.status_code == 200, "it answers")
    check("bom1::abc" in body, "the request id is reported, which is the useful part")
    for secret in ("SECRET_TOKEN_VALUE", "SECRET_SIGNATURE_VALUE", "SECRET_SESSION_VALUE"):
        check(secret not in body, f"{secret.split('_')[1].lower()} header is not echoed")
    check("oidc" not in body.lower(), "the oidc token is not present under any name")


def test_topic_input_is_sanitised():
    print("\nA typed topic cannot become shell syntax in the workflow")
    sys.path.insert(0, str(ROOT / "api"))
    from index import clean_topic

    check(clean_topic("motorcycles") == "motorcycles", "an ordinary topic is untouched")
    check(clean_topic("") == "motorcycles", "empty falls back to the default")
    check(clean_topic("   ") == "motorcycles", "whitespace falls back too")
    check("$(" not in clean_topic("bikes $(rm -rf /)"), "command substitution is stripped")
    check("`" not in clean_topic("bikes `whoami`"), "backticks are stripped")
    check("\n" not in clean_topic("bikes\nrm -rf /"), "newlines cannot be smuggled in")
    check(len(clean_topic("x" * 500)) <= 80, "the length is capped")
    check(clean_topic("AI & finance, 2026") == "AI & finance, 2026", "normal punctuation survives")


# ---- the crew ---------------------------------------------------------------


def test_crew_wiring():
    print("\nEach agent has exactly the tools its own stage needs")
    try:
        from newsbot.crew import build_agents, build_tasks
    except ModuleNotFoundError as exc:
        print(f"  SKIP  crewai is not installed here ({exc.name})")
        return

    researcher, editor, distributor = build_agents(llm=None)
    names = lambda agent: {getattr(t, "name", "") for t in agent.tools}

    check(names(researcher) == {"News Fetcher"}, "the researcher only searches")
    check(names(editor) == {"Intelligent Summarizer"}, "the editor only summarises")
    check(
        names(distributor) == {"Slack Bot", "Google Sheets Logger"},
        "the distributor posts and logs, and cannot fetch or rewrite",
    )

    tasks = build_tasks(researcher, editor, distributor)
    check(len(tasks) == 3, "three tasks, one per stage")
    check(tasks[1].context == [tasks[0]], "summarising receives the fetched articles")
    check(tasks[2].context == [tasks[1]], "distribution receives the summaries")


if __name__ == "__main__":
    for test in (
        test_fetch_sends_the_right_search,
        test_fetch_deduplicates,
        test_fetch_without_a_key_says_so,
        test_fetch_errors_never_quote_the_key,
        test_fetch_empty_is_explained,
        test_summarise_returns_items,
        test_summarise_repairs_an_invented_url,
        test_summarise_rejects_bad_json,
        test_slack_blocks_carry_headline_summary_and_link,
        test_slack_escapes_markup,
        test_slack_truncates_long_digests,
        test_slack_needs_configuration,
        test_slack_explains_not_in_channel,
        test_slack_uses_the_webhook_when_there_is_no_token,
        test_sheets_writes_a_header_then_the_rows,
        test_sheets_skips_the_header_when_present,
        test_sheets_key_can_come_from_a_file_or_the_variable,
        test_sheets_explains_a_permission_error,
        test_an_agent_cannot_supply_the_news,
        test_settings_default_to_motorcycles,
        test_redaction,
        test_debug_endpoint_leaks_no_credentials,
        test_topic_input_is_sanitised,
        test_crew_wiring,
    ):
        test()

    print()
    if failures:
        print(f"{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        sys.exit(1)
    print("All checks passed.")
