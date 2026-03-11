import logging
import re
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
from xml.etree import ElementTree as ET

import httpx

logger = logging.getLogger(__name__)

GOOGLE_NEWS_BASE = "https://news.google.com/rss/search"
SOURCE_QUERIES = {
    "google_news": "latest world news",
    "reuters_world": "reuters world",
    "bbc_world": "bbc world",
    "finance": "stock market economy finance",
    "sports": "football soccer nba tennis",
    "entertainment": "movie music celebrity hollywood",
    "tech": "ai chip software openai microsoft google",
}


def _strip_html(value: str) -> str:
    return re.sub(r"<[^>]+>", "", value or "").strip()


def _parse_pub_date(value: str) -> str:
    if not value:
        return ""
    try:
        dt = parsedate_to_datetime(value)
        return dt.isoformat()
    except Exception:
        return ""


def _normalize_one(item: ET.Element, source: str) -> dict:
    title = (item.findtext("title") or "").strip()
    link = (item.findtext("link") or "").strip()
    description = _strip_html(item.findtext("description") or "")
    pub_date = _parse_pub_date(item.findtext("pubDate") or "")
    source_node = item.find("source")
    source_name = (source_node.text or "").strip() if source_node is not None and source_node.text else source

    return {
        "uri": link,
        "url": link,
        "title": title,
        "description": description,
        "content": description,
        "author": source_name or "Google News",
        "dateTime": pub_date,
        "image": "",
        "source_name": source_name or source,
        "category": source,
    }


def fetch_news(source: str, limit: int = 20) -> list[dict]:
    safe_limit = max(1, min(int(limit), 100))
    source_key = (source or "").strip().lower()
    query = SOURCE_QUERIES.get(source_key, "latest world news")
    url = (
        f"{GOOGLE_NEWS_BASE}?q={quote_plus(query)}"
        f"&hl=en-US&gl=US&ceid=US:en"
    )

    try:
        response = httpx.get(url, timeout=20.0, follow_redirects=True, headers={"User-Agent": "news-crawler/1.0"})
        response.raise_for_status()
        root = ET.fromstring(response.text)
        items = root.findall(".//item")
        return [_normalize_one(item, source_key or "google_news") for item in items][:safe_limit]
    except Exception as e:
        logger.exception("my_crawler fetch_news failed source=%s error=%s", source, e)
        return []