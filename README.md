# Dispatch

**An autonomous newsroom assistant, built with CrewAI · By Shuja Jamal**

Three agents collaborate once a day: one finds the day's news on a topic, one edits it into a short digest, and one delivers that digest to Slack and records it in a spreadsheet. Nobody has to press anything. When you do want to press something, there is a web page with a topic box and a **Run now** button.

A dispatch is a report filed from the field, which is what this sends. It is also what GitHub calls the thing the button does.

![CrewAI](https://img.shields.io/badge/agents-CrewAI-1f4e79)
![Groq](https://img.shields.io/badge/llm-Groq-8b3a2b)
![Serper](https://img.shields.io/badge/search-Serper-1b7a43)
![Vercel](https://img.shields.io/badge/panel-Vercel-333333)
![Actions](https://img.shields.io/badge/schedule-GitHub_Actions-4b3b8f)

**Live panel:** [news-automation-bot-crew-ai.vercel.app](https://news-automation-bot-crew-ai.vercel.app)

---

## What happens on a run

```
topic  ->  News Researcher  ->  News Editor  ->  Newsroom Distributor
              NewsFetcher       Summarizer        SlackBot + SheetsLogger
              (Serper)          (Groq)            (Slack)   (Google Sheets)
```

1. **News Researcher** searches for articles on the topic published in the last day, and drops syndicated repeats of the same story.
2. **News Editor** sends the whole batch to Groq in one request, which is what lets the model merge two reports of one event rather than summarising both. It writes a headline, two or three sentences, and up to three key points per story.
3. **Newsroom Distributor** posts the digest to Slack as linked headlines with summaries beneath, then appends one row per story to Google Sheets.

Each agent holds only the tools its own stage needs. The editor cannot post to Slack, so it cannot post a digest it has not finished; the distributor has no summariser, so it cannot quietly rewrite the editor's copy on the way out.

---

## Where each piece runs, and why

This is the one design decision worth reading before the code.

| | Runs on | Why there |
| :--- | :--- | :--- |
| **The pipeline** | GitHub Actions | CrewAI and its dependencies are over a gigabyte installed, and a full run takes minutes. Vercel's Python functions are capped well below both |
| **The control panel** | Vercel | A page and two small endpoints, which is exactly what a serverless function is good at |
| **The schedule** | GitHub Actions `schedule` | Free, and it lives next to the code it runs |

So the Vercel app does not run the crew. It **dispatches** it: the **Run now** button calls the GitHub API to start the workflow with the topic you typed, and the page reads the run history back from the same API. The button starts the real pipeline, the same one the daily schedule starts.

That split is not a workaround for something that nearly fit. Installing `crewai` pulls in `litellm`, `chromadb`, `onnxruntime` and `tokenizers`; the serverless limit is 250 MB unzipped. It was never going to fit, and pretending otherwise would have meant a demo that only worked when you pressed the button and never on a schedule.

---

## The four tools

Each is a CrewAI custom tool written with the [`@tool` decorator](https://docs.crewai.com/en/learn/create-custom-tools#using-the-tool-decorator). The decorator turns a plain function into something an agent can call: the signature becomes the argument schema and the docstring becomes the description the model reads when deciding whether to use it, which is why the docstrings here are written for the model rather than for a maintainer.

| Tool | File | Arguments | What it does |
| :--- | :--- | :--- | :--- |
| **NewsFetcherTool** | [`tools/news_fetcher.py`](newsbot/tools/news_fetcher.py) | `topic`, `count` | Searches Serper's news endpoint, scoped to the last day, and deduplicates |
| **SummarizerTool** | [`tools/summarizer.py`](newsbot/tools/summarizer.py) | `topic` | One Groq request for the whole batch, in JSON mode, returning structured items |
| **SlackBotTool** | [`tools/slack_bot.py`](newsbot/tools/slack_bot.py) | `topic` | Posts Block Kit messages: linked headline, summary, key points, source |
| **SheetsLoggerTool** | [`tools/sheets_logger.py`](newsbot/tools/sheets_logger.py) | `topic` | Appends Date, Headline, Summary, Source URL, creating the header and tab if needed |

The wrappers are deliberately thin. All four call a plain function in [`newsbot/core/`](newsbot/core) that does the actual work and imports no agent framework at all, which is what makes the whole pipeline testable without a model in the loop.

### No tool takes the news as an argument

Look at that arguments column again. Nothing in it can carry a story: the articles and the finished digest live in a [run record](newsbot/record.py), and each tool reads what it needs from there.

That is not how this was first written, and the reason it changed is the most useful thing I learned building it. Running the crew end to end for real, the summariser hit a Groq rate limit, and the editor agent filled the gap by **writing eight motorcycle stories of its own**, each with a plausible headline, a named publication and a url that did not exist, then passing them on as though they had been fetched. Nothing in the pipeline was broken. It would simply have posted confident, sourced, entirely invented news to Slack and written it into the spreadsheet as a permanent record.

Then, when the same agent tried passing the real article list back in, Groq rejected the request outright with a 400: the tool declared a string parameter and the model sent a JSON array, which fails Groq's tool argument validation.

Both failures came from one decision, which was asking an agent to carry a payload between tools. So it no longer does. The agents still decide what to call and in what order, which is the part they are good at. The contents of the pipeline can no longer be typed by a model.

One consequence is not obvious and cost some time: a tool with *no* arguments does not work either. CrewAI emits a schema with `required` present and `properties` missing, which Groq rejects as invalid before the model ever sees it. So every tool keeps one harmless scalar, which is why the summariser and the logger take a topic they use only for labelling.

**The summariser does not trust the model with urls either.** Every url that comes back is checked against the urls that went in. An unrecognised one is mapped back to the real article by headline, and an item matching nothing is dropped. A confident summary pointing at a page that does not exist is worse than no summary.

**The report comes from the record, not the crew.** Row counts and article counts are what the tools actually did. An agent summarising its own work is a narrator, not a log.

---

## Setting up the keys

All four services have a free tier. The pipeline runs with whatever subset you configure: no Slack credentials means it still summarises and logs, and a missing spreadsheet does not stop the digest reaching Slack.

**Serper**, for search. Sign up at [serper.dev](https://serper.dev) and copy the key. The free tier is 2500 searches, and a daily run uses one.

**Groq**, for summarising. Create a key at [console.groq.com](https://console.groq.com). The default model is `llama-3.3-70b-versatile`.

**Slack**, for delivery. Either way works:

- *A webhook*, which is quicker. In your Slack app, turn on Incoming Webhooks, add one to a channel, and use that URL as `SLACK_WEBHOOK_URL`. No scopes, no install review.
- *A bot token*, which is the Slack API proper. Give the app the `chat:write` scope, install it, and use the `xoxb-` token as `SLACK_BOT_TOKEN` with the channel as `SLACK_CHANNEL`. **Invite the bot to that channel** with `/invite @yourbot`, or Slack answers `not_in_channel` and nothing arrives.

**Google Sheets**, for the record. In Google Cloud, enable the Sheets API, create a service account, and download a JSON key. Then the step everyone misses: open your spreadsheet, press Share, and give the service account's `client_email` address **Editor** access. A service account has no access to your files simply because you created it.

The key can be supplied two ways, because the two places this runs want different things. In GitHub Actions, `GOOGLE_SERVICE_ACCOUNT_JSON` holds the key file pasted in exactly as downloaded, newlines and all. Locally, set `GOOGLE_SERVICE_ACCOUNT_FILE` to the path of that file instead: a `.env` is read one line at a time, so a pretty printed key pasted into it would silently stop at the first newline. If that happens anyway, the error says so rather than reporting invalid JSON and leaving you to work out why.

---

## Deploying

### The pipeline, on GitHub Actions

In the repository, under **Settings, Secrets and variables, Actions**, add these secrets:

```
SERPER_API_KEY
GROQ_API_KEY
SLACK_BOT_TOKEN          or  SLACK_WEBHOOK_URL
SLACK_CHANNEL                (with the bot token)
GOOGLE_SHEETS_ID
GOOGLE_SERVICE_ACCOUNT_JSON  (the whole key file, pasted in)
```

Optionally, as *variables* rather than secrets: `GROQ_MODEL`, `GOOGLE_SHEETS_TAB`, `NEWS_ARTICLE_COUNT`.

[`.github/workflows/news.yml`](.github/workflows/news.yml) then runs daily at 07:00 UTC, and on demand. GitHub queues scheduled jobs on shared runners, so treat the time as approximate.

### The control panel, on Vercel

Import the repository at [vercel.com/new](https://vercel.com/new). No build command and no framework preset are needed: [`vercel.json`](vercel.json) points every route at the one Python function. Then set the environment variables:

```
GITHUB_REPOSITORY   = slider79/News-Automation-Bot-CrewAI
GH_TOKEN            = a fine grained token, Actions: read and write, this repo only
GITHUB_WORKFLOW_FILE = news.yml
GITHUB_REF_NAME     = main
APP_SECRET          = optional, see below
```

Create the token under **GitHub, Settings, Developer settings, Personal access tokens, Fine grained**. Grant it **Actions: Read and write** on this repository alone. It is called `GH_TOKEN` because `GITHUB_` is a reserved prefix on some hosts, though the app reads either name.

**The routing does not work the way the config suggests.** `vercel.json` rewrites every path to the one function, and that rewrite *replaces* the path rather than preserving it: deployed, a request to `/` arrives at the function as `/api/index`, and so does everything else. The first deployment therefore answered every url, including `/api/index` itself, with FastAPI's own 404, which looks like a dead site and is actually a running app that has been handed a path it has no route for.

Rather than guess which path Vercel passes, [`api/index.py`](api/index.py) declares the tidy routes and then a pair of catch-alls that decide from an `action` query parameter, which rewrites do preserve. The page sends both, so it works whichever survives, and running it locally still uses the real routes. `?action=debug` reports how a request arrived, which is the one thing about the deployment that cannot be checked from outside it.

That debug endpoint is also a small lesson. Its first version returned every `x-vercel-*` header, on the reasoning that platform headers are not secrets. They are: the set includes `x-vercel-oidc-token`, a signed JWT identifying the project which can be federated into cloud providers, and a public endpoint was handing it to anyone who asked. It now reports an allowlist of three routing headers. A deny list would have had to stay right about every header Vercel adds in future.

**Two things to know before the button works.**

A workflow cannot be dispatched until it exists on the default branch and has been seen by GitHub, so push first, then deploy. And GitHub returns 422 rather than a helpful message if the workflow does not declare the input being passed, which is why `topic` is declared in the workflow file.

**On leaving the button open.** With `APP_SECRET` unset, anyone who finds the URL can start a run, spending your Actions minutes and Groq quota. It ships unset so the deployment works the moment it goes up. Set it to any phrase and the page grows a passphrase field, and the dispatch endpoint rejects requests without it.

---

## Running it locally

```bash
git clone https://github.com/slider79/News-Automation-Bot-CrewAI.git
cd News-Automation-Bot-CrewAI

python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS or Linux

pip install -r requirements-crew.txt
cp .env.example .env            # then fill in the keys
```

```bash
python run_pipeline.py --topic "motorcycles"
```

Two flags are worth knowing:

```bash
python run_pipeline.py --direct    # the four tools in order, no agents, no agent turns
python run_pipeline.py --quiet     # without the crew's step by step reasoning
```

`--direct` is how to check that Serper, Groq, Slack and Sheets are all wired up correctly. It runs the same four tools in the same order, so a failure there is a credential problem, and a failure only under the crew is an orchestration problem. Separating those two saved a great deal of guessing.

**Python 3.12 or 3.13.** On 3.14, installing `crewai` makes pip backtrack to a numpy with no wheel for that version and then try to compile it from source, which fails. The workflow pins 3.12.

---

## Tests

```bash
python tests/test_newsbot.py
```

No network, no model, no credentials. Every outbound call is faked, so the checks cover the things that go quietly wrong: what is actually sent to each service, what is done with what comes back, that a hallucinated url is caught and repaired, that an API error never quotes the key that was in the request, that a typed topic cannot become shell syntax, and that each agent holds only the tools its stage needs.

One test exists purely because of the invented-news failure above. It asserts the shape of every tool: that none of them accepts anything but a scalar, that each declares at least one parameter, and that all three delivery tools refuse to act on an empty run. Those three properties are what make the failure structurally impossible rather than merely unlikely, so they are worth a test that fails loudly if someone adds a convenient `items_json` parameter back.

---

## Project structure

```
.
├── api/index.py                  the Vercel app: page, dispatch, run history
├── newsbot/
│   ├── core/                     the work, as plain functions, no CrewAI import
│   │   ├── fetching.py           Serper
│   │   ├── summarising.py        Groq
│   │   ├── slack.py              Slack Block Kit
│   │   └── sheets.py             Google Sheets REST
│   ├── tools/                    those functions as CrewAI tools, via @tool
│   ├── crew.py                   three agents, three chained tasks
│   ├── pipeline.py               one run, through the crew or straight through
│   ├── record.py                 what the tools really did, for the report
│   ├── models.py                 Article and NewsItem
│   └── config.py                 environment, and secret redaction
├── run_pipeline.py               the command line entry point Actions runs
├── .github/workflows/news.yml    daily schedule and manual dispatch
├── requirements.txt              what Vercel installs
├── requirements-crew.txt         what the pipeline installs
├── vercel.json
├── tests/test_newsbot.py
└── .env.example
```

---

## Notes

**Why one Groq request instead of one per article.** Cheaper, and better: a model that sees only one article cannot know another paper covered the same story, so deduplication has to happen with the batch in view.

**Why the search is scoped to the last day.** A news search without a time window returns the most linked articles, which are usually months old. `qdr:d` is what makes this a daily digest rather than a greatest hits list.

**Why Groq is reached through the `openai/` provider.** The obvious spelling, `model="groq/llama-3.3-70b-versatile"`, does not work on CrewAI 1.x. Groq is not one of its native providers, and the LiteLLM fallback that used to cover everything else is no longer installed with the package. Rather than pull LiteLLM back in for the sake of one prefix, [`crew.py`](newsbot/crew.py) points the native OpenAI provider at Groq's OpenAI compatible endpoint, which is what that endpoint is for.

**Why the topic is passed through the environment.** In the workflow, `inputs.topic` is set as an environment variable rather than interpolated into the shell command. Interpolating untrusted input into a `run:` block is the standard GitHub Actions injection hole. The web app also strips the topic to a small allowlist of characters before it ever reaches GitHub, so there are two independent reasons it cannot become a command.

**What is not built.** There is no database and no state between runs: each run starts from a fresh search, which is why CrewAI's memory is switched off. The spreadsheet is the record.

---

*By Shuja Jamal, August 2026.*
