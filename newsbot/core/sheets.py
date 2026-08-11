"""Append the digest to a Google Sheet, one row per story.

This talks to the Sheets REST API over an authorised session rather than going
through the discovery client. It needs only google-auth, it makes no discovery
request on startup, and the three calls involved are plain HTTP, which is far
easier to reason about than a dynamically built client object.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from ..config import ConfigError, optional, redact, require
from ..models import NewsItem

BASE = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
HEADER = ["Date", "Headline", "Summary", "Source URL"]
DEFAULT_TAB = "News"


class SheetsError(RuntimeError):
    """Raised when the spreadsheet cannot be written."""


def log_to_sheets(items: list[NewsItem], session=None) -> str:
    """Append one row per item and return a one line result for the crew."""
    if not items:
        raise SheetsError("There is nothing to log.")

    sheet_id = require(
        "GOOGLE_SHEETS_ID",
        "It is the long id in the spreadsheet url, between /d/ and /edit.",
    )
    tab = optional("GOOGLE_SHEETS_TAB", DEFAULT_TAB)
    session = session or _authorised_session()

    _ensure_header(session, sheet_id, tab)

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = [[stamp, item.headline, item.summary, item.url] for item in items]

    response = session.post(
        f"{BASE}/{sheet_id}/values/{tab}!A:D:append",
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
        json={"values": rows},
        timeout=30,
    )
    _raise_for_status(response, sheet_id)

    return f"Logged {len(rows)} rows to the '{tab}' tab."


def _authorised_session():
    """Build a session that signs every request with the service account.

    Imported lazily so that the rest of the package, the tests and the web app
    do not need google-auth installed to be usable.
    """
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
    except ModuleNotFoundError:
        raise ConfigError(
            "google-auth is not installed. It is in requirements-crew.txt."
        ) from None

    raw = require(
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "Paste the whole service account JSON key file into the variable.",
    )

    try:
        info = json.loads(raw)
    except json.JSONDecodeError:
        raise ConfigError(
            "GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON. Paste the key file "
            "exactly as downloaded, including the braces."
        ) from None

    try:
        credentials = service_account.Credentials.from_service_account_info(
            info, scopes=SCOPES
        )
    except Exception as exc:  # the library raises several unrelated types here
        raise ConfigError(f"The service account key was rejected: {redact(str(exc))}") from None

    return AuthorizedSession(credentials)


def _ensure_header(session, sheet_id: str, tab: str) -> None:
    """Write the header row once, on a sheet that does not have one yet."""
    response = session.get(f"{BASE}/{sheet_id}/values/{tab}!A1:D1", timeout=30)

    if response.status_code == 400:
        # An unparseable range means the tab does not exist, which is worth
        # fixing rather than reporting, since a fresh spreadsheet has one tab
        # called Sheet1 and nobody renames it before the first run.
        _add_tab(session, sheet_id, tab)
    else:
        _raise_for_status(response, sheet_id)
        if response.json().get("values"):
            return

    update = session.put(
        f"{BASE}/{sheet_id}/values/{tab}!A1:D1",
        params={"valueInputOption": "RAW"},
        json={"values": [HEADER]},
        timeout=30,
    )
    _raise_for_status(update, sheet_id)


def _add_tab(session, sheet_id: str, tab: str) -> None:
    response = session.post(
        f"{BASE}/{sheet_id}:batchUpdate",
        json={"requests": [{"addSheet": {"properties": {"title": tab}}}]},
        timeout=30,
    )
    if response.status_code >= 400:
        _raise_for_status(response, sheet_id)


def _raise_for_status(response, sheet_id: str) -> None:
    if response.status_code < 400:
        return

    if response.status_code in (401, 403):
        raise SheetsError(
            "Google refused the request. Share the spreadsheet with the service "
            "account's client_email address, giving it Editor access, and check "
            "the Sheets API is enabled on the project."
        )
    if response.status_code == 404:
        raise SheetsError(
            f"No spreadsheet with id {sheet_id[:8]}... was found. Check GOOGLE_SHEETS_ID."
        )
    raise SheetsError(f"Google Sheets returned status {response.status_code}.")


__all__ = ["log_to_sheets", "SheetsError", "HEADER"]
