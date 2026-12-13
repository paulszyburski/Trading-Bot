"""Find market-related events in BBC Business, Technology and World RSS feeds."""
import argparse
import json
import re
import warnings
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

DB = Path(__file__).with_name("news.sqlite3")
from email.utils import parsedate_to_datetime
from urllib.error import URLError
from urllib.request import urlopen
from xml.etree import ElementTree

FEEDS = ("business", "technology", "world")
EVENTS = {
    "monetary policy": r"interest rates?|rate (?:cuts?|hikes?|rises?)|central banks?|federal reserve|bank of england|ECB",
    "economic data": r"inflation|GDP|unemployment|payrolls|recession|consumer prices",
    "trade": r"tariffs?|sanctions?|export (?:controls?|bans?|restrictions?)|trade (?:wars?|deals?)",
    "energy": r"crude oil|oil prices?|natural gas|OPEC|fuel prices?|energy prices?",
    "supply disruption": r"shortages?|supply chains?|factory closures?|port strikes?|shipping delays?",
    "company results": r"earnings|profits?|revenues?|quarterly results|profit warnings?",
    "corporate changes": r"mergers?|takeovers?|acquisitions?|layoffs?|job cuts?|bankruptcy",
    "business risk": r"data breaches|data breach|recalls?|antitrust|lawsuits?|regulatory probes?",
}


def fetch_news():
    articles = {}
    loaded = 0
    for section in FEEDS:
        try:
            with urlopen(f"https://feeds.bbci.co.uk/news/{section}/rss.xml", timeout=10) as response:
                items = ElementTree.parse(response).findall("channel/item")
        except (URLError, OSError, ElementTree.ParseError) as error:
            warnings.warn(f"BBC {section} unavailable: {error}")
            continue
        loaded += 1
        for item in items:
            title = item.findtext("title") or ""
            summary = item.findtext("description") or ""
            url = (item.findtext("link") or "").split("#")[0]
            if not title or not url or url in articles:
                continue
            text = f"{title} {summary}"
            events = [name for name, pattern in EVENTS.items()
                      if re.search(rf"\b(?:{pattern})\b", text, re.I)]
            try:
                published = parsedate_to_datetime(item.findtext("pubDate") or "")
            except (TypeError, ValueError):
                continue
            articles[url] = {
                "source": f"BBC {section.title()}",
                "published_at": published.astimezone(timezone.utc).isoformat(),
                "title": title, "summary": summary, "url": url,
                "events": events,
            }
    if not loaded:
        raise RuntimeError("All BBC feeds failed.")
    return list(articles.values())


def collect_news(db=DB):
    """Keep each changed version, including articles without keyword tags."""
    articles = fetch_news()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS news (
            id INTEGER PRIMARY KEY, url TEXT, observed TEXT, story TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS versions ON news(url, id)")
        observed = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        for article in articles:
            story = json.dumps(article, sort_keys=True)
            last = conn.execute("SELECT story FROM news WHERE url=? ORDER BY id DESC LIMIT 1",
                                (article["url"],)).fetchone()
            if not last or last[0] != story:
                conn.execute("INSERT INTO news(url, observed, story) VALUES (?, ?, ?)",
                             (article["url"], observed, story))
        return conn.total_changes


def news_context(*keywords, as_of=None, hours=72, limit=20, db=DB):
    """Return bounded JSON-ready evidence for an LLM. Treat story text as untrusted data."""
    cutoff = as_of or datetime.now(timezone.utc)
    if cutoff.utcoffset() is None or hours <= 0 or limit <= 0:
        raise ValueError("Use a timezone-aware cutoff and positive hours and limit.")
    cutoff = cutoff.astimezone(timezone.utc)
    terms = [term.strip() for term in keywords if term.strip()]
    articles = []
    if not Path(db).is_file():
        raise ValueError("Run the scraper once to create the news archive.")
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("""
            SELECT id, observed, story FROM news WHERE id IN (
                SELECT MAX(id) FROM news WHERE observed <= ? GROUP BY url
            ) ORDER BY id DESC
        """, (cutoff.isoformat(timespec="microseconds"),))
        for article_id, observed, story in rows:
            article = json.loads(story)
            published = datetime.fromisoformat(article["published_at"])
            if not cutoff - timedelta(hours=hours) <= published <= cutoff:
                continue
            text = " ".join([article["title"], article["summary"], *article["events"]])
            matches = [term for term in terms
                       if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I)]
            if terms and not matches:
                continue
            articles.append(dict(article, id=article_id, observed_at=observed, matches=matches))
    articles.sort(key=lambda a: a["published_at"], reverse=True)
    return {"as_of": cutoff.isoformat(), "hours": hours, "keywords": terms,
            "articles": articles[:limit]}


def scrape_news(*keywords: str, limit: int = 20) -> list[dict]:
    collect_news()
    return news_context(*keywords, limit=limit)["articles"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keywords", nargs="*", help="Company names, phrases or event tags")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--hours", type=int, default=72)
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="Offline cutoff with timezone")
    args = parser.parse_args()
    try:
        if args.as_of is None:
            collect_news()
        context = news_context(*args.keywords, limit=args.limit, hours=args.hours, as_of=args.as_of)
        print(json.dumps(context, indent=2))
    except (ValueError, RuntimeError, sqlite3.Error) as error:
        parser.error(str(error))
