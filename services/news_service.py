import logging
import os
import time

import httpx
from datetime import datetime
from typing import Optional 
from sqlalchemy.ext.asyncio import AsyncSession
from crud import news as news_crud

logger = logging.getLogger(__name__)
API_KEY = os.getenv("NEWSAPI_API_KEY", "").strip()
url = "https://newsapi.ai/api/v1/article/getArticles"
AUTHOR_MAX_LENGTH = 50


def _truncate(value: Optional[str], max_length: int) -> Optional[str]:
    if value is None:
        return None
    return value[:max_length]


def get_news():
    if not API_KEY:
        return {
            "code": 500,
            "message": "NEWSAPI_API_KEY 未配置",
            "data": {
                "list": [],
                "total": 0,
                "hasMore": False
            }
        }

    payload = {
        "apiKey": API_KEY,
        "query": {
            "$query": {
                "keywords": "AI",
                "lang": "eng"
            }
        },
        "resultType": "articles",
        "articlesCount": 5
    }

    try:
        response = httpx.post(url, json=payload, timeout=20.0)
        response.raise_for_status()

        data = response.json()
        articles = data.get("articles", {}).get("results", [])
        normalized_articles = [
            normalize_external_article(article, index)
            for index, article in enumerate(articles)
        ]

        return {
            "code": 200,
            "message": "获取外部新闻成功",
            "data": {
                "list": normalized_articles,
                "total": len(normalized_articles),
                "hasMore": False
            }
        }
    except Exception as e:
        return {
            "code": 500,
            "message": f"获取外部新闻失败: {str(e)}",
            "data": {
                "list": [],
                "total": 0,
                "hasMore": False
            }
        }


def normalize_external_article(article, index):
    return {
        "id": f"external-{index}",
        "title": article.get("title", ""),
        "description": article.get("body", "")[:180],
        "content": article.get("body", ""),
        "image": article.get("image", ""),
        "author": ", ".join(
            item.get("name", "") if isinstance(item, dict) else str(item)
            for item in article.get("authors", [])
            if (item.get("name") if isinstance(item, dict) else str(item))
             ) or article.get("source", {}).get("title", "External"),
        "publishTime": article.get("dateTime"),
        "views": 0,
        "categoryId": -1,
        "link": article.get("url"),
        "source": "external"
    }

def _pick_external_id(article: dict) -> str:
    return (article.get("uri") or article.get("url") or "").strip()


def _normalize_author(article: dict) -> str:
    authors = article.get("authors", [])
    names = [
        item.get("name", "").strip() if isinstance(item, dict) else str(item).strip()
        for item in authors
    ]
    names = [name for name in names if name]
    if names:
        return ", ".join(names)
    return article.get("source", {}).get("title", "External")


def _parse_publish_time(value: Optional[str]) -> datetime:
    if not value:
        return datetime.now()
    # newsapi 常见是 ISO 格式，如 2026-03-09T10:00:00Z
    iso_value = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_value)
    except ValueError:
        return datetime.now()
    

def normalize_external_article_for_db(
    article: dict,
    category_id: int,
    category_map: Optional[dict[str, int]] = None,
    fallback_id: Optional[int] = None
) -> Optional[dict]:
    external_id = _pick_external_id(article)
    if not external_id:
        return None  # 没有稳定唯一标识，后续同步应跳过

    if category_map:
        safe_fallback_id = fallback_id if fallback_id is not None else category_id
        category_id = _map_external_category_id(article, category_map, safe_fallback_id)

    body = article.get("body", "") or ""
    title = (article.get("title", "") or "").strip()
    image = (article.get("image") or "").strip() or None
    link = (article.get("url") or "").strip() or None

    return {
        "external_id": _truncate(external_id, 1000),
        "title": _truncate(title, 255) or "",
        "description": body[:500],
        "content": body,
        "image": _truncate(image, 255),
        "author": _truncate(_normalize_author(article) or "", AUTHOR_MAX_LENGTH),
        "publish_time": _parse_publish_time(article.get("dateTime")),
        "link": _truncate(link, 500),
        "source": "external"[:20],
        "is_external": True,
        "category_id": category_id,
        "views": 0,
    }




async def fetch_external_news(
    category_id: int,
    articles_count: int = 20,
    category_map: Optional[dict[str, int]] = None,
    fallback_id: Optional[int] = None
) -> list[dict]:
    if not API_KEY:
        raise RuntimeError("NEWSAPI_API_KEY 未配置")

    payload = {
        "apiKey": API_KEY,
        "query": {"$query": {"keywords": "AI", "lang": "eng"}},
        "resultType": "articles",
        "articlesCount": articles_count,
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        data = response.json()
    articles = data.get("articles", {}).get("results", [])

    db_payloads = []
    for article in articles:
        mapped = normalize_external_article_for_db(
            article,
            category_id,
            category_map=category_map,
            fallback_id=fallback_id
        )
        if mapped is not None:
            db_payloads.append(mapped)

    return db_payloads


async def sync_external_news(
    db: AsyncSession, category_id: int, articles_count: int = 20
) -> dict:
    started_at = time.perf_counter()

    category_map = await news_crud.get_category_name_id_map(db)
    fallback_id = category_map.get("AI外部", category_id)
    fetched_payloads = await fetch_external_news(
        category_id,
        articles_count,
        category_map=category_map,
        fallback_id=fallback_id
    )

    result = {
        "fetched": len(fetched_payloads),
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "failed": [],
        "categoryHits": {},
        "elapsedMs": 0,
    }

    for payload in fetched_payloads:
        category_key = str(payload.get("category_id"))
        result["categoryHits"][category_key] = result["categoryHits"].get(category_key, 0) + 1
        try:
            async with db.begin_nested():
                status, _ = await news_crud.upsert_external_news(db, payload)
            if status == "created":
                result["created"] += 1
            elif status == "updated":
                result["updated"] += 1
            else:
                result["skipped"] += 1
        except Exception as e:
            result["failed"].append({
                "external_id": payload.get("external_id"),
                "error": str(e),
            })

    result["elapsedMs"] = int((time.perf_counter() - started_at) * 1000)
    logger.info(
        "sync_external_news finished fetched=%s created=%s updated=%s skipped=%s failed=%s elapsedMs=%s",
        result["fetched"],
        result["created"],
        result["updated"],
        result["skipped"],
        len(result["failed"]),
        result["elapsedMs"],
    )
    return result


def _build_text_for_classify(article: dict) -> str:
    title = (article.get("title") or "").lower()
    body = (article.get("body") or "").lower()
    source = ((article.get("source") or {}).get("title") or "").lower()
    return f"{title} {body} {source}"


def _map_external_category_id(article: dict, category_map: dict[str, int], fallback_id: int) -> int:
    text = _build_text_for_classify(article)

    rules = [
        ("体育", ["nba", "football", "soccer", "tennis", "olympic", "sport"]),
        ("财经", ["stock", "market", "economy", "finance", "inflation", "fed"]),
        ("娱乐", ["movie", "music", "celebrity", "netflix", "box office"]),
        ("科技", ["ai", "tech", "chip", "software", "openai", "google", "microsoft"]),
        ("国际", ["war", "election", "government", "policy", "nato", "un"]),
    ]

    for category_name, keywords in rules:
        if category_name in category_map and any(k in text for k in keywords):
            return category_map[category_name]

    # 匹配不到就进 AI外部（兜底）
    return fallback_id


async def check_external_api_health(timeout: float = 5.0) -> bool:
    if not API_KEY:
        return False

    payload = {
        "apiKey": API_KEY,
        "query": {"$query": {"keywords": "AI", "lang": "eng"}},
        "resultType": "articles",
        "articlesCount": 1,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
        return True
    except Exception:
        return False

