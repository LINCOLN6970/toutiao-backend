import time
import re
import os
import importlib
import logging
from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from crud import news as news_crud

logger = logging.getLogger(__name__)
AUTHOR_MAX_LENGTH = 50


NOISE_PATTERNS = [
    r"请不吝点赞[、,\s]*订阅[、,\s]*转发[、,\s]*打赏支持.*",
    r"点赞[、,\s]*订阅[、,\s]*转发.*",
]


def _truncate(value: Optional[str], max_length: int) -> Optional[str]:
    if value is None:
        return None
    return value[:max_length]


def _parse_publish_time(value: Optional[str]) -> datetime:
    """
    优先兼容 ISO 时间字符串；失败时回退为当前时间。
    """
    if not value:
        return datetime.now()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return datetime.now()


def _clean_noise_text(value: str) -> str:
    text = value or ""
    for pattern in NOISE_PATTERNS:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)
    return text.strip()


def _normalize_item(raw_item: dict) -> dict:
    """
    把你爬虫返回的字段统一成内部标准结构。
    你可以按自己的真实字段名改这里。
    """
    title = _clean_noise_text((raw_item.get("title") or "").strip())
    description = _clean_noise_text((raw_item.get("description") or raw_item.get("summary") or "").strip())
    content = _clean_noise_text((raw_item.get("content") or raw_item.get("description") or "").strip())

    return {
        "external_id": (raw_item.get("uri") or raw_item.get("url") or raw_item.get("link") or "").strip(),
        "title": title,
        "description": description,
        "content": content,
        "image": (raw_item.get("image") or raw_item.get("image_url") or "").strip() or None,
        "author": (raw_item.get("author") or raw_item.get("source_name") or "Crawler").strip(),
        "publish_time_raw": raw_item.get("publish_time") or raw_item.get("pubDate") or raw_item.get("dateTime"),
        "link": (raw_item.get("url") or raw_item.get("link") or "").strip() or None,
        "category_text": (raw_item.get("category") or raw_item.get("tag") or "").strip().lower(),
        "source_name": (raw_item.get("source_name") or raw_item.get("source") or "").strip().lower(),
    }


def _map_category_id(normalized: dict, category_map: dict[str, int], fallback_id: int) -> int:
    """
    分类策略：来源优先 + 关键词兜底 + 回收桶 fallback。
    """
    source = normalized.get("source_name", "")
    text = " ".join(
        [
            normalized.get("title", ""),
            normalized.get("description", ""),
            normalized.get("content", ""),
            normalized.get("category_text", ""),
            source,
        ]
    ).lower()

    # 1) 来源优先（你可按自己的来源补充）
    source_to_category = {
        "espn": "体育",
        "bloomberg": "财经",
        "reuters": "国际",
        "bbc": "国际",
    }
    preferred = source_to_category.get(source)
    if preferred and preferred in category_map:
        return category_map[preferred]

    # 2) 关键词兜底
    rules = [
        ("体育", ["nba", "football", "soccer", "tennis", "olympic", "sport"]),
        ("财经", ["stock", "market", "economy", "finance", "inflation", "fed"]),
        ("娱乐", ["movie", "music", "celebrity", "netflix", "box office"]),
        ("科技", ["ai", "tech", "chip", "software", "openai", "google", "microsoft"]),
        ("国际", ["war", "election", "government", "policy", "nato", "un", "world"]),
    ]
    for category_name, keywords in rules:
        if category_name in category_map and any(k in text for k in keywords):
            return category_map[category_name]

    # 3) 回收桶
    return fallback_id


def _build_payload(normalized: dict, category_id: int, source: str) -> Optional[dict]:
    external_id = normalized.get("external_id", "")
    if not external_id:
        return None

    return {
        "external_id": _truncate(external_id, 1000),
        "title": _truncate(normalized.get("title", ""), 255) or "Untitled",
        "description": _truncate(normalized.get("description", ""), 500) or "",
        "content": normalized.get("content", "") or "",
        "image": _truncate(normalized.get("image"), 255),
        "author": _truncate(normalized.get("author", "Crawler"), AUTHOR_MAX_LENGTH),
        "publish_time": _parse_publish_time(normalized.get("publish_time_raw")),
        "link": _truncate(normalized.get("link"), 500),
        "source": _truncate(f"crawler:{source}", 20) or "crawler",
        "is_external": True,
        "category_id": category_id,
        "views": 0,
    }


async def _fetch_crawler_items(source: str, limit: int) -> list[dict]:
    """
    真实爬虫接入入口：
    - 支持 async 函数或 sync 函数
    - 返回值统一要求为 list[dict]
    - 环境变量 CRAWLER_FETCHER 用于声明函数路径
      例如: CRAWLER_FETCHER="services.my_crawler:fetch_news"
    """
    fetcher = (os.getenv("CRAWLER_FETCHER") or "").strip()
    if fetcher and ":" in fetcher:
        module_name, func_name = fetcher.split(":", 1)
        try:
            mod = importlib.import_module(module_name.strip())
            fn = getattr(mod, func_name.strip())
            result = fn(source=source, limit=limit)
            if hasattr(result, "__await__"):
                result = await result
            if isinstance(result, list):
                return [item for item in result[:limit] if isinstance(item, dict)]
            logger.warning("CRAWLER_FETCHER returned non-list type: %s", type(result).__name__)
        except Exception:
            logger.exception("CRAWLER_FETCHER call failed fetcher=%s", fetcher)
            # 爬虫异常时回退空列表，主流程通过 fetched=0 暴露问题
            return []
    elif fetcher:
        logger.warning("Invalid CRAWLER_FETCHER format, expected module:function, got: %s", fetcher)
    else:
        logger.info("CRAWLER_FETCHER not set, using mock crawler data")

    # 未配置真实爬虫时，回退 mock，便于本地联调
    mock = [
        {
            "url": "https://example.com/news/a1",
            "title": "AI chip market grows",
            "description": "Tech and finance both impacted by AI chips.",
            "author": "Demo Bot",
            "dateTime": "2026-03-09T10:00:00Z",
            "source_name": "reuters",
        },
        {
            "url": "https://example.com/news/a2",
            "title": "Football world cup preview",
            "description": "Sport teams prepare for major event.",
            "author": "Demo Bot",
            "dateTime": "2026-03-09T11:00:00Z",
            "source_name": "espn",
        },
    ]
    return mock[:limit]

async def run_crawler_sync(
    db: AsyncSession,
    source: str,
    limit: int = 20,
    fallback_category_id: Optional[int] = None,
) -> dict:
    started_at = time.perf_counter()

    category_map = await news_crud.get_category_name_id_map(db)
    fallback_id = fallback_category_id or category_map.get("AI外部", 1)

    raw_items = await _fetch_crawler_items(source=source, limit=limit)

    result = {
        "fetched": len(raw_items),
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "failed": [],
        "categoryHits": {},
        "elapsedMs": 0,
    }

    for raw_item in raw_items:
        try:
            normalized = _normalize_item(raw_item)
            category_id = _map_category_id(normalized, category_map, fallback_id)
            payload = _build_payload(normalized, category_id, source)

            if payload is None:
                result["skipped"] += 1
                continue

            ckey = str(category_id)
            result["categoryHits"][ckey] = result["categoryHits"].get(ckey, 0) + 1

            async with db.begin_nested():
                status, _ = await news_crud.upsert_external_news(db, payload)
            if status == "created":
                result["created"] += 1
            elif status == "updated":
                result["updated"] += 1
            else:
                result["skipped"] += 1

        except Exception as e:
            result["failed"].append(
                {
                    "external_id": raw_item.get("url") or raw_item.get("link"),
                    "error": str(e),
                }
            )

    result["elapsedMs"] = int((time.perf_counter() - started_at) * 1000)
    return result