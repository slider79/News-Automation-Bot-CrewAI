"""The two shapes that travel through the pipeline.

They travel in the run record rather than through the agents. Keeping them as
dataclasses rather than loose dicts is what lets the tools have a contract with
each other without a model in the middle retyping the contents.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Article:
    """One search result, before it has been summarised."""

    headline: str
    url: str
    source: str = ""
    published: str = ""
    snippet: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "Article":
        return cls(
            headline=str(raw.get("headline") or raw.get("title") or "").strip(),
            url=str(raw.get("url") or raw.get("link") or "").strip(),
            source=str(raw.get("source") or "").strip(),
            published=str(raw.get("published") or raw.get("date") or "").strip(),
            snippet=str(raw.get("snippet") or "").strip(),
        )


@dataclass
class NewsItem:
    """One summarised story, ready to be posted and logged."""

    headline: str
    summary: str
    url: str
    source: str = ""
    published: str = ""
    points: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "NewsItem":
        points = raw.get("points") or []
        if isinstance(points, str):
            points = [points]
        return cls(
            headline=str(raw.get("headline") or raw.get("title") or "").strip(),
            summary=str(raw.get("summary") or "").strip(),
            url=str(raw.get("url") or raw.get("link") or "").strip(),
            source=str(raw.get("source") or "").strip(),
            published=str(raw.get("published") or raw.get("date") or "").strip(),
            points=[str(p).strip() for p in points if str(p).strip()],
        )


__all__ = ["Article", "NewsItem"]
