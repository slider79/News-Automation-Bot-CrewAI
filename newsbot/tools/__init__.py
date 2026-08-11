"""The four custom CrewAI tools, built with the @tool decorator.

Each one is thin: it calls the plain function in newsbot.core that does the
work, writes the outcome to the run record, and returns a short line the agent
can reason about.

**No tool takes the news as an argument, and that is the important part.** The
articles and the finished digest live in the run record. Every tool takes at
most a topic string and a count, both scalars, and nothing that could carry a
story.

Two failures in one live run led to that. The summariser hit a rate limit, and
the editor agent filled the gap by writing eight motorcycle stories of its own,
each with a plausible headline and a url that did not exist, and passed them on
as though they had been fetched. Then, when it tried passing the real article
list back in, Groq rejected the call with a 400: the tool declared a string
parameter and the model sent a JSON array, which fails Groq's tool argument
validation.

Both came from asking an agent to carry a payload between tools. It no longer
does. The agents decide what to call and in what order, which is what they are
good at; the contents of the pipeline can no longer be typed by a model.

One consequence is worth recording, because it is not obvious. A tool with no
arguments at all does not work here either: CrewAI emits a schema carrying
`required` with no `properties`, and Groq rejects that outright as invalid.
Every tool therefore keeps one harmless scalar, which is why the summariser and
the logger take a topic they use only for labelling.
"""

from .news_fetcher import news_fetcher_tool
from .sheets_logger import sheets_logger_tool
from .slack_bot import slack_bot_tool
from .summarizer import summarizer_tool

ALL_TOOLS = [
    news_fetcher_tool,
    summarizer_tool,
    slack_bot_tool,
    sheets_logger_tool,
]

__all__ = [
    "news_fetcher_tool",
    "summarizer_tool",
    "slack_bot_tool",
    "sheets_logger_tool",
    "ALL_TOOLS",
]
