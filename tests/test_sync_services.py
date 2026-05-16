import unittest
from unittest.mock import AsyncMock, patch

from services import crawler_service, news_service


class _NestedTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self):
        self.rollback = AsyncMock()
        self.begin_nested_calls = 0

    def begin_nested(self):
        self.begin_nested_calls += 1
        return _NestedTransaction()


class SyncServiceTests(unittest.IsolatedAsyncioTestCase):
    def test_external_author_is_truncated_to_schema_limit(self):
        article = {
            "uri": "external-1",
            "title": "Title",
            "body": "Body",
            "authors": [{"name": "A" * 80}],
        }

        payload = news_service.normalize_external_article_for_db(article, category_id=1)

        self.assertEqual(news_service.AUTHOR_MAX_LENGTH, len(payload["author"]))

    def test_crawler_author_is_truncated_to_schema_limit(self):
        normalized = {
            "external_id": "crawler-1",
            "title": "Title",
            "description": "Description",
            "content": "Content",
            "author": "B" * 80,
        }

        payload = crawler_service._build_payload(normalized, category_id=1, source="feed")

        self.assertEqual(crawler_service.AUTHOR_MAX_LENGTH, len(payload["author"]))

    async def test_external_sync_failure_does_not_rollback_prior_items(self):
        db = _FakeSession()
        payloads = [
            {"external_id": "ok", "category_id": 1},
            {"external_id": "bad", "category_id": 1},
        ]

        with (
            patch.object(news_service.news_crud, "get_category_name_id_map", AsyncMock(return_value={})),
            patch.object(news_service, "fetch_external_news", AsyncMock(return_value=payloads)),
            patch.object(
                news_service.news_crud,
                "upsert_external_news",
                AsyncMock(side_effect=[("created", object()), RuntimeError("boom")]),
            ),
        ):
            result = await news_service.sync_external_news(db, category_id=1)

        self.assertEqual(1, result["created"])
        self.assertEqual(1, len(result["failed"]))
        self.assertEqual(2, db.begin_nested_calls)
        db.rollback.assert_not_awaited()

    async def test_crawler_sync_failure_does_not_rollback_prior_items(self):
        db = _FakeSession()
        raw_items = [
            {"url": "https://example.com/ok", "title": "ok", "description": "body"},
            {"url": "https://example.com/bad", "title": "bad", "description": "body"},
        ]

        with (
            patch.object(crawler_service.news_crud, "get_category_name_id_map", AsyncMock(return_value={})),
            patch.object(crawler_service, "_fetch_crawler_items", AsyncMock(return_value=raw_items)),
            patch.object(
                crawler_service.news_crud,
                "upsert_external_news",
                AsyncMock(side_effect=[("created", object()), RuntimeError("boom")]),
            ),
        ):
            result = await crawler_service.run_crawler_sync(db, source="feed", fallback_category_id=1)

        self.assertEqual(1, result["created"])
        self.assertEqual(1, len(result["failed"]))
        self.assertEqual(2, db.begin_nested_calls)
        db.rollback.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
