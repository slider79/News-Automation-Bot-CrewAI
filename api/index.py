"""The Vercel app: a control panel for the pipeline.

It does not run the crew. CrewAI and its dependencies are far larger than a
serverless function is allowed to be, and a full run takes longer than a
function is allowed to live, so the pipeline lives in GitHub Actions where it
has neither limit. This app is the front door to it: it dispatches a run with
the topic you type, and it reads back the history of runs from the same API.

The whole page is served from here as one document. A serverless bundle is
assembled from the files the build detects, and a stylesheet that fails to be
included is a broken page, so there is nothing to include.
"""

from __future__ import annotations

import os
import re

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

GITHUB_API = "https://api.github.com"
DEFAULT_TOPIC = "motorcycles"
MAX_TOPIC_LENGTH = 80
TIMEOUT_SECONDS = 20

app = FastAPI(title="News Automation Bot", docs_url=None, redoc_url=None)

# Nothing this app returns should be cached. Vercel runs with rewrite caching
# on, and every answer here is either live state, the run history, or a
# diagnostic. A stale run list is merely confusing; a stale diagnostic is
# actively misleading, which cost some time when a fixed response kept coming
# back with the old body.
NO_STORE = {"Cache-Control": "no-store, max-age=0"}


def json_response(payload: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code, headers=NO_STORE)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip().strip('"').strip("'")


def _repo() -> str:
    repo = _env("GITHUB_REPOSITORY")
    if not repo or "/" not in repo:
        raise HTTPException(
            status_code=503,
            detail=(
                "GITHUB_REPOSITORY is not set on this deployment. It should look "
                "like owner/repository."
            ),
        )
    return repo


def _token() -> str:
    token = _env("GH_TOKEN") or _env("GITHUB_TOKEN")
    if not token:
        raise HTTPException(
            status_code=503,
            detail=(
                "No GitHub token is set on this deployment, so runs cannot be "
                "started from here. Set GH_TOKEN to a token with Actions write "
                "access to the repository."
            ),
        )
    return token


def _workflow() -> str:
    return _env("GITHUB_WORKFLOW_FILE", "news.yml")


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {_token()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _check_secret(supplied: str | None) -> None:
    """Optional shared secret in front of the dispatch endpoint.

    Without it the button is open to the internet, and every press spends
    Actions minutes and Groq quota. It is off by default so the deployment
    works the moment it goes up, and turning it on is one variable.
    """
    expected = _env("APP_SECRET")
    if not expected:
        return
    if not supplied or supplied.strip() != expected:
        raise HTTPException(status_code=401, detail="Wrong or missing passphrase.")


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------
_TOPIC_ALLOWED = re.compile(r"[^A-Za-z0-9 ,.'&+/-]")


def clean_topic(raw: str | None) -> str:
    """Reduce a typed topic to something safe to hand to a workflow input.

    The value ends up in a shell command inside the workflow, so everything
    outside a small allowlist is dropped rather than escaped. A topic is a few
    words; nothing legitimate is lost, and quoting mistakes cannot become
    command injection.
    """
    topic = (raw or "").strip()
    if not topic:
        return DEFAULT_TOPIC

    topic = _TOPIC_ALLOWED.sub(" ", topic)
    topic = " ".join(topic.split())[:MAX_TOPIC_LENGTH].strip()
    return topic or DEFAULT_TOPIC


class RunRequest(BaseModel):
    topic: str | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/health")
async def health() -> JSONResponse:
    return json_response(
        {
            "ok": True,
            "repository_configured": bool(_env("GITHUB_REPOSITORY")),
            "token_configured": bool(_env("GH_TOKEN") or _env("GITHUB_TOKEN")),
            "passphrase_required": bool(_env("APP_SECRET")),
            "workflow": _workflow(),
            "default_topic": DEFAULT_TOPIC,
        }
    )


@app.post("/api/run")
async def run(request: RunRequest, x_app_secret: str | None = Header(default=None)):
    """Ask GitHub Actions to run the pipeline now, on the given topic."""
    _check_secret(x_app_secret)
    topic = clean_topic(request.topic)
    url = f"{GITHUB_API}/repos/{_repo()}/actions/workflows/{_workflow()}/dispatches"
    ref = _env("GITHUB_REF_NAME", "main")

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        try:
            response = await client.post(
                url, headers=_headers(), json={"ref": ref, "inputs": {"topic": topic}}
            )
        except httpx.HTTPError:
            raise HTTPException(status_code=502, detail="Could not reach GitHub.") from None

    if response.status_code == 204:
        return json_response({"ok": True, "topic": topic})

    raise HTTPException(status_code=502, detail=_explain_dispatch(response.status_code, ref))


def _explain_dispatch(status: int, ref: str) -> str:
    """GitHub's dispatch errors are all 404 or 422, and mean different things."""
    if status in (401, 403):
        return "GitHub rejected the token. It needs Actions write access to this repository."
    if status == 404:
        return (
            "GitHub could not find the workflow. Check GITHUB_REPOSITORY and "
            "GITHUB_WORKFLOW_FILE, and that the workflow file exists on the "
            f"'{ref}' branch."
        )
    if status == 422:
        return (
            "GitHub refused the inputs. The workflow must have run at least once "
            f"on '{ref}' and declare a workflow_dispatch input called topic."
        )
    return f"GitHub returned status {status}."


@app.get("/api/runs")
async def runs():
    """The last few runs, so the page can show whether anything is happening."""
    url = f"{GITHUB_API}/repos/{_repo()}/actions/workflows/{_workflow()}/runs"

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        try:
            response = await client.get(
                url, headers=_headers(), params={"per_page": 8}
            )
        except httpx.HTTPError:
            raise HTTPException(status_code=502, detail="Could not reach GitHub.") from None

    if response.status_code >= 400:
        raise HTTPException(
            status_code=502, detail=f"GitHub returned status {response.status_code}."
        )

    payload = response.json().get("workflow_runs") or []
    return json_response(
        {
            "runs": [
                {
                    "id": item.get("id"),
                    "status": item.get("status"),
                    "conclusion": item.get("conclusion"),
                    "started": item.get("run_started_at"),
                    "event": item.get("event"),
                    "url": item.get("html_url"),
                    "title": item.get("display_title"),
                }
                for item in payload
            ]
        }
    )


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse(PAGE, headers=NO_STORE)


# ---------------------------------------------------------------------------
# Path independent dispatch
#
# The routes above are the real ones and are what a local run uses. On Vercel
# they were never reached: every request, including /api/index itself, came
# back as this app's own 404, which means the path the function receives is not
# the path the browser asked for. A rewrite that sends /(.*) to one function
# does not necessarily hand that function the original path.
#
# Rather than guess at which path it does get, the handlers below match any
# path at all and decide from the `action` query parameter, which rewrites do
# preserve. The page calls its endpoints with both the tidy path and the
# parameter, so whichever survives, the right thing happens.
# ---------------------------------------------------------------------------
@app.post("/{_path:path}", include_in_schema=False)
async def any_post(
    request: Request,
    body: RunRequest,
    x_app_secret: str | None = Header(default=None),
):
    if request.query_params.get("action") != "run" and not request.url.path.endswith("/run"):
        raise HTTPException(status_code=404, detail="Not found.")
    return await run(body, x_app_secret)


@app.get("/{_path:path}", include_in_schema=False)
async def any_get(request: Request):
    action = request.query_params.get("action")
    if action == "health":
        return await health()
    if action == "runs":
        return await runs()
    if action == "debug":
        # Reports how the request arrived, which is the one thing about this
        # deployment that cannot be checked from outside it.
        #
        # The header list is an allowlist, and it has to be. The first version
        # returned every x-vercel-* header, which on Vercel includes
        # x-vercel-oidc-token: a signed JWT identifying the project, usable for
        # federating into cloud providers. A public endpoint handed it to
        # anyone who asked. "Only platform headers" is not the same as "no
        # secrets", and a deny list would have to be right about every header
        # Vercel adds in future, which is not a bet worth taking.
        return json_response(
            {
                "path_seen": request.url.path,
                "root_path": request.scope.get("root_path", ""),
                "raw_path": str(request.scope.get("raw_path", b"") or b"", "utf-8", "replace"),
                "routing": {
                    name: request.headers.get(name, "")
                    for name in ("x-vercel-id", "x-vercel-deployment-url", "x-matched-path")
                },
            }
        )
    return HTMLResponse(PAGE, headers=NO_STORE)


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>News Automation Bot</title>
<meta name="description" content="An autonomous newsroom assistant: fetch, summarise, post to Slack, log to Sheets." />
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' fill='%23191919'/%3E%3Crect x='14' y='16' width='36' height='4' fill='%23e8e6e3'/%3E%3Crect x='14' y='26' width='26' height='3' fill='%238b8783'/%3E%3Crect x='14' y='34' width='30' height='3' fill='%238b8783'/%3E%3Crect x='14' y='42' width='20' height='3' fill='%238b8783'/%3E%3C/svg%3E" />
<style>
  :root {
    --bg: #191919;
    --panel: #202020;
    --raised: #262626;
    --ink: #e8e6e3;
    --muted: #8b8783;
    --line: #2f2f2f;
    --line-strong: #3d3d3d;
    --accent: #e8e6e3;
    --good: #6ba368;
    --bad: #c4695f;
    --busy: #c9a227;
    --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif;
    font-size: 15px;
    line-height: 1.6;
  }
  .wrap { max-width: 760px; margin: 0 auto; padding: 56px 20px 80px; }

  h1 { font-size: 1.5rem; font-weight: 600; margin: 0; letter-spacing: -0.01em; }
  .sub { color: var(--muted); margin: 8px 0 0; font-size: 0.92rem; }

  .label {
    font-family: var(--mono); font-size: 0.68rem; text-transform: uppercase;
    letter-spacing: 0.12em; color: var(--muted); margin: 34px 0 10px;
  }

  .box { border: 1px solid var(--line); background: var(--panel); }
  .box + .box { border-top: none; }

  .row { display: flex; }
  .row input {
    flex: 1; min-width: 0; background: transparent; border: none; outline: none;
    color: var(--ink); font: inherit; padding: 14px 16px;
  }
  .row input::placeholder { color: var(--muted); }

  button {
    font: inherit; font-size: 0.88rem; cursor: pointer; color: var(--ink);
    background: var(--raised); border: none; border-left: 1px solid var(--line);
    padding: 0 22px; transition: background 120ms ease, color 120ms ease;
  }
  button:hover:not(:disabled) { background: var(--line-strong); }
  button:disabled { color: var(--muted); cursor: default; }

  .hint { color: var(--muted); font-size: 0.82rem; margin: 10px 0 0; }
  .hint code { font-family: var(--mono); font-size: 0.92em; color: var(--ink); }

  .msg { padding: 13px 16px; font-size: 0.88rem; border: 1px solid var(--line); }
  .msg.good { border-left: 2px solid var(--good); }
  .msg.bad { border-left: 2px solid var(--bad); }
  .msg.busy { border-left: 2px solid var(--busy); }

  .item {
    display: flex; align-items: baseline; gap: 12px; padding: 12px 16px;
    border-bottom: 1px solid var(--line); text-decoration: none; color: inherit;
  }
  .item:last-child { border-bottom: none; }
  .item:hover { background: var(--raised); }
  .dot { width: 7px; height: 7px; flex: none; border-radius: 50%; background: var(--muted); }
  .dot.good { background: var(--good); }
  .dot.bad { background: var(--bad); }
  .dot.busy { background: var(--busy); }
  .item .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .item .when { font-family: var(--mono); font-size: 0.74rem; color: var(--muted); flex: none; }

  .empty { padding: 14px 16px; color: var(--muted); font-size: 0.88rem; }

  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  td { padding: 11px 16px; border-bottom: 1px solid var(--line); vertical-align: top; }
  tr:last-child td { border-bottom: none; }
  td:first-child { color: var(--muted); width: 34%; }

  footer { margin-top: 46px; color: var(--muted); font-size: 0.8rem; }
  a { color: var(--ink); }
  :focus-visible { outline: 1px solid var(--muted); outline-offset: 2px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>News Automation Bot</h1>
  <p class="sub">
    Three CrewAI agents find the day's news on a topic, summarise it, post it to
    Slack and log it to a spreadsheet. It runs once a day on its own. Use this to
    run it now.
  </p>

  <div class="label">Run the pipeline</div>
  <div class="box row">
    <input id="topic" type="text" placeholder="motorcycles" autocomplete="off"
           maxlength="80" aria-label="Topic" />
    <button id="go">Run now</button>
  </div>
  <div class="box row" id="secret-row" hidden>
    <input id="secret" type="password" placeholder="Passphrase" autocomplete="off"
           aria-label="Passphrase" />
  </div>
  <p class="hint">Leave the topic empty to use the default, <code>motorcycles</code>.</p>

  <div id="status"></div>

  <div class="label">Recent runs</div>
  <div class="box" id="runs"><div class="empty">Loading.</div></div>

  <div class="label">Configuration</div>
  <div class="box"><table id="config"><tr><td>Loading</td><td></td></tr></table></div>

  <footer>By Shuja Jamal. The pipeline runs in GitHub Actions; this page starts it.</footer>
</div>

<script>
const $ = (id) => document.getElementById(id);
let needsSecret = false;

function say(kind, text) {
  $("status").innerHTML =
    '<div class="msg ' + kind + '">' + escapeHtml(text) + "</div>";
}

function escapeHtml(text) {
  const d = document.createElement("div");
  d.textContent = text;
  return d.innerHTML;
}

function ago(iso) {
  if (!iso) return "";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return Math.round(seconds) + "s ago";
  if (seconds < 3600) return Math.round(seconds / 60) + "m ago";
  if (seconds < 86400) return Math.round(seconds / 3600) + "h ago";
  return Math.round(seconds / 86400) + "d ago";
}

function stateOf(run) {
  if (run.status !== "completed") return "busy";
  return run.conclusion === "success" ? "good" : "bad";
}

async function loadConfig() {
  try {
    const res = await fetch("/api/health?action=health");
    const cfg = await res.json();
    needsSecret = cfg.passphrase_required;
    $("secret-row").hidden = !needsSecret;
    $("config").innerHTML = [
      ["Repository", cfg.repository_configured ? "configured" : "not set"],
      ["GitHub token", cfg.token_configured ? "configured" : "not set"],
      ["Workflow", cfg.workflow],
      ["Default topic", cfg.default_topic],
    ]
      .map((r) => "<tr><td>" + r[0] + "</td><td>" + escapeHtml(String(r[1])) + "</td></tr>")
      .join("");
  } catch (err) {
    $("config").innerHTML = "<tr><td>Status</td><td>unavailable</td></tr>";
  }
}

async function loadRuns() {
  try {
    const res = await fetch("/api/runs?action=runs");
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      $("runs").innerHTML =
        '<div class="empty">' + escapeHtml(body.detail || "Cannot read runs.") + "</div>";
      return;
    }
    const data = await res.json();
    if (!data.runs.length) {
      $("runs").innerHTML = '<div class="empty">No runs yet.</div>';
      return;
    }
    $("runs").innerHTML = data.runs
      .map(
        (run) =>
          '<a class="item" href="' + escapeHtml(run.url || "#") + '" target="_blank" rel="noopener">' +
          '<span class="dot ' + stateOf(run) + '"></span>' +
          '<span class="name">' + escapeHtml(run.title || "run") + "</span>" +
          '<span class="when">' + escapeHtml(run.event || "") + " · " + ago(run.started) + "</span>" +
          "</a>"
      )
      .join("");
  } catch (err) {
    $("runs").innerHTML = '<div class="empty">Cannot read runs.</div>';
  }
}

async function start() {
  const button = $("go");
  button.disabled = true;
  say("busy", "Asking GitHub to start a run.");

  try {
    const headers = { "Content-Type": "application/json" };
    if (needsSecret) headers["X-App-Secret"] = $("secret").value;

    const res = await fetch("/api/run?action=run", {
      method: "POST",
      headers,
      body: JSON.stringify({ topic: $("topic").value }),
    });
    const body = await res.json().catch(() => ({}));

    if (res.ok) {
      say("good", "Started a run on '" + body.topic + "'. It takes a minute or two.");
      setTimeout(loadRuns, 4000);
      setTimeout(loadRuns, 12000);
    } else {
      say("bad", body.detail || "The run could not be started.");
    }
  } catch (err) {
    say("bad", "The request failed.");
  } finally {
    button.disabled = false;
  }
}

$("go").addEventListener("click", start);
$("topic").addEventListener("keydown", (e) => {
  if (e.key === "Enter") start();
});

loadConfig();
loadRuns();
setInterval(loadRuns, 30000);
</script>
</body>
</html>
"""
