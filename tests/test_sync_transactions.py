import unittest

from services import crawler_service, news_service


class FakeNestedTransaction:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        self.db.entered_nested += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.db.exited_nested += 1
        return False


class FakeSession:
    def __init__(self):
        self.entered_nested = 0
        self.exited_nested = 0
        self.rollback_count = 0

    def begin_nested(self):
        return FakeNestedTransaction(self)

    async def rollback(self):
        self.rollback_count += 1


class SyncTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_external_sync_does_not_rollback_prior_successes_on_item_failure(self):
        db = FakeSession()
        payloads = [
            {"external_id": "ok-1", "category_id": 15},
            {"external_id": "bad", "category_id": 15},
            {"external_id": "ok-2", "category_id": 15},
        ]
        original_category_map = news_service.news_crud.get_category_name_id_map
        original_fetch = news_service.fetch_external_news
        original_upsert = news_service.news_crud.upsert_external_news

        async def fake_category_map(_db):
            return {"AI外部": 15}

        async def fake_fetch(*_args, **_kwargs):
            return payloads

        async def fake_upsert(_db, payload):
            if payload["external_id"] == "bad":
                raise ValueError("broken payload")
            return "created", object()

        news_service.news_crud.get_category_name_id_map = fake_category_map
        news_service.fetch_external_news = fake_fetch
        news_service.news_crud.upsert_external_news = fake_upsert
        try:
            result = await news_service.sync_external_news(db, category_id=15)
        finally:
            news_service.news_crud.get_category_name_id_map = original_category_map
            news_service.fetch_external_news = original_fetch
            news_service.news_crud.upsert_external_news = original_upsert

        self.assertEqual(result["created"], 2)
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(db.entered_nested, 3)
        self.assertEqual(db.exited_nested, 3)
        self.assertEqual(db.rollback_count, 0)

    async def test_crawler_sync_does_not_rollback_prior_successes_on_item_failure(self):
        db = FakeSession()
        raw_items = [
            {"url": "https://example.com/ok-1", "title": "AI story"},
            {"url": "https://example.com/bad", "title": "AI story"},
            {"url": "https://example.com/ok-2", "title": "AI story"},
        ]
        original_category_map = crawler_service.news_crud.get_category_name_id_map
        original_fetch = crawler_service._fetch_crawler_items
        original_upsert = crawler_service.news_crud.upsert_external_news

        async def fake_category_map(_db):
            return {"AI外部": 15, "科技": 16}

        async def fake_fetch(*_args, **_kwargs):
            return raw_items

        async def fake_upsert(_db, payload):
            if payload["external_id"] == "https://example.com/bad":
                raise ValueError("broken payload")
            return "created", object()

        crawler_service.news_crud.get_category_name_id_map = fake_category_map
        crawler_service._fetch_crawler_items = fake_fetch
        crawler_service.news_crud.upsert_external_news = fake_upsert
        try:
            result = await crawler_service.run_crawler_sync(
                db=db,
                source="test",
                limit=3,
                fallback_category_id=15,
            )
        finally:
            crawler_service.news_crud.get_category_name_id_map = original_category_map
            crawler_service._fetch_crawler_items = original_fetch
            crawler_service.news_crud.upsert_external_news = original_upsert

        self.assertEqual(result["created"], 2)
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(db.entered_nested, 3)
        self.assertEqual(db.exited_nested, 3)
        self.assertEqual(db.rollback_count, 0)


if __name__ == "__main__":
    unittest.main()
