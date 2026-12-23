"""
fetch_news.py — Fetch and filter articles from RSS feeds.

Returns a dict mapping topic_id -> list of article dicts.
Each article dict has: title, summary, link, source, published, score.
"""

import feedparser
import requests
import json
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from bs4 import BeautifulSoup

from textmatch import keyword_pattern, same_work, strip_outlet, title_words


def load_config(base_dir: str):
    with open(f"{base_dir}/config/providers.json") as f:
        providers = json.load(f)
    with open(f"{base_dir}/config/topics.json") as f:
        topics = json.load(f)
    with open(f"{base_dir}/config/settings.json") as f:
        settings = json.load(f)
    return providers, topics, settings


def parse_published(entry):
    """Parse published date from a feedparser entry, returning UTC datetime."""
    for attr in ("published_parsed", "updated_parsed"):
        val = getattr(entry, attr, None)
        if val:
            try:
                return datetime(*val[:6], tzinfo=timezone.utc)
            except Exception:
                pass
    # Try raw string fields
    for attr in ("published", "updated"):
        raw = getattr(entry, attr, None)
        if raw:
            try:
                return parsedate_to_datetime(raw).astimezone(timezone.utc)
            except Exception:
                pass
    return None


def score_article(entry_text: str, keywords: list[str]) -> int:
    """Number of keywords found in the text as whole words."""
    return sum(1 for kw in keywords if keyword_pattern(kw).search(entry_text))


def rank_articles(articles: list[dict], topic: dict, limit: int) -> list[dict]:
    """The daily report's articles for a topic, best first: a keyword in the title
    counts 2 and one only in the summary 1, ties go to the newest (undated last),
    and near-identical titles (one wire story in several outlets) are kept once."""
    scored = []
    for art in articles:
        in_title = score_article(art["title"], topic["keywords"])
        anywhere = score_article(f"{art['title']} {art['summary']}", topic["keywords"])
        if anywhere:
            published = "" if art["published"] == "unknown" else art["published"]
            scored.append((in_title + anywhere, published, art))
    scored.sort(key=lambda s: s[:2], reverse=True)

    kept, kept_words = [], []
    for score, _, art in scored:
        words = title_words(strip_outlet(art["title"]))
        if any(same_work(words, k) for k in kept_words):
            continue
        kept.append({**art, "score": score})
        kept_words.append(words)
        if len(kept) == limit:
            break
    return kept


def clean_html(raw: str) -> str:
    """Strip HTML tags and collapse whitespace."""
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    text = soup.get_text(separator=" ")
    return re.sub(r"\s+", " ", text).strip()


def fetch_all(base_dir: str):
    """
    Fetch articles from all RSS providers and return the top-N per topic
    (see rank_articles).
    """
    providers, topics, settings = load_config(base_dir)
    hours_lookback = settings.get("hours_lookback", 24)
    max_articles = settings.get("max_articles_per_topic", 20)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_lookback)

    articles = []
    seen_urls = set()

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; NewsCollectorBot/1.0; "
            "+https://github.com/Linwitness/news_collector)"
        )
    }

    for provider in providers:
        name = provider["name"]
        rss_url = provider["rss"]
        print(f"  Fetching {name} …")
        try:
            resp = requests.get(rss_url, headers=headers, timeout=15)
            resp.raise_for_status()
            feed = feedparser.parse(resp.content)
        except Exception as e:
            print(f"    WARNING: could not fetch {rss_url}: {e}")
            continue

        for entry in feed.entries:
            link = getattr(entry, "link", "") or ""
            if not link or link in seen_urls:
                continue

            published = parse_published(entry)
            # If no date, accept article (don't skip — some feeds omit dates)
            if published and published < cutoff:
                continue

            title = clean_html(getattr(entry, "title", ""))
            summary = clean_html(
                getattr(entry, "summary", "") or getattr(entry, "description", "")
            )
            articles.append(
                {
                    "title": title,
                    "summary": summary[:800],  # truncate for prompt size
                    "link": link,
                    "source": name,
                    "published": published.strftime("%Y-%m-%d %H:%M UTC")
                    if published
                    else "unknown",
                }
            )
            seen_urls.add(link)

    result = {}
    for topic in topics:
        result[topic["id"]] = rank_articles(articles, topic, max_articles)
        print(f"  Topic '{topic['name']}': {len(result[topic['id']])} articles found")

    return result


if __name__ == "__main__":
    import sys, os

    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    articles = fetch_all(base)
    for tid, arts in articles.items():
        print(f"\n=== {tid} ===")
        for a in arts[:3]:
            print(f"  [{a['score']}] {a['title']} ({a['source']})")
