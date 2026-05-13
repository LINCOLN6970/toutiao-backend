import unittest

from routers import news as news_router
from services import crawler_service, news_service


class FakeNestedTransaction:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        self.db.begin_nested_calls += 1

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakeDb:
    def __init__(self):
        self.begin_nested_calls = 0
        self.rollback_calls = 0

    def begin_nested(self):
        return FakeNestedTransaction(self)

    async def rollback(self):
        self.rollback_calls += 1


class FailingStatusRedis:
    def __init__(self):
        self.status_write_attempted = False
        self.lock_released = False

    async def set(self, key, *args, **kwargs):
        if key.startswith("lock:crawler:sync:"):
            return True
        if key.startswith("crawler:sync:last:"):
            self.status_write_attempted = True
            raise RuntimeError("redis status write failed")
        return True

    async def keys(self, pattern):
        return []

    async def delete(self, *keys):
        return 0

    async def eval(self, *args):
        self.lock_released = True
        return 1


class SyncCorrectnessTests(unittest.TestCase):
    def test_external_news_author_fits_model_column(self):
        article = {
            "uri": "article-1",
            "title": "A title",
            "body": "Body",
            "authors": [{"name": "A" * 80}],
            "source": {"title": "External Source"},
        }

        payload = news_service.normalize_external_article_for_db(article, category_id=1)

        self.assertIsNotNone(payload)
        self.assertLessEqual(len(payload["author"]), news_service.AUTHOR_MAX_LENGTH)
        self.assertEqual(payload["author"], "A" * news_service.AUTHOR_MAX_LENGTH)

    def test_crawler_author_fits_model_column(self):
        normalized = crawler_service._normalize_item(
            {
                "url": "https://example.com/news/1",
                "title": "Crawler title",
                "description": "Crawler body",
                "author": "B" * 80,
            }
        )

        payload = crawler_service._build_payload(normalized, category_id=1, source="demo")

        self.assertIsNotNone(payload)
        self.assertLessEqual(len(payload["author"]), crawler_service.AUTHOR_MAX_LENGTH)
        self.assertEqual(payload["author"], "B" * crawler_service.AUTHOR_MAX_LENGTH)


class AsyncSyncCorrectnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_external_sync_bad_item_does_not_full_rollback_prior_items(self):
        original_fetch = news_service.fetch_external_news
        original_map = news_service.news_crud.get_category_name_id_map
        original_upsert = news_service.news_crud.upsert_external_news
        db = FakeDb()

        async def fake_fetch(*args, **kwargs):
            return [
                {"external_id": "good", "category_id": 1},
                {"external_id": "bad", "category_id": 1},
            ]

        async def fake_map(db):
            return {"AI外部": 1}

        async def fake_upsert(db, payload):
            if payload["external_id"] == "bad":
                raise ValueError("bad row")
            return "created", object()

        news_service.fetch_external_news = fake_fetch
        news_service.news_crud.get_category_name_id_map = fake_map
        news_service.news_crud.upsert_external_news = fake_upsert
        try:
            result = await news_service.sync_external_news(db, category_id=1)
        finally:
            news_service.fetch_external_news = original_fetch
            news_service.news_crud.get_category_name_id_map = original_map
            news_service.news_crud.upsert_external_news = original_upsert

        self.assertEqual(result["created"], 1)
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(db.begin_nested_calls, 2)
        self.assertEqual(db.rollback_calls, 0)

    async def test_crawler_sync_bad_item_does_not_full_rollback_prior_items(self):
        original_fetch = crawler_service._fetch_crawler_items
        original_map = crawler_service.news_crud.get_category_name_id_map
        original_upsert = crawler_service.news_crud.upsert_external_news
        db = FakeDb()

        async def fake_fetch(*args, **kwargs):
            return [
                {"url": "https://example.com/good", "title": "Good", "description": "Body"},
                {"url": "https://example.com/bad", "title": "Bad", "description": "Body"},
            ]

        async def fake_map(db):
            return {}

        async def fake_upsert(db, payload):
            if payload["external_id"].endswith("/bad"):
                raise ValueError("bad row")
            return "created", object()

        crawler_service._fetch_crawler_items = fake_fetch
        crawler_service.news_crud.get_category_name_id_map = fake_map
        crawler_service.news_crud.upsert_external_news = fake_upsert
        try:
            result = await crawler_service.run_crawler_sync(db, source="demo", fallback_category_id=1)
        finally:
            crawler_service._fetch_crawler_items = original_fetch
            crawler_service.news_crud.get_category_name_id_map = original_map
            crawler_service.news_crud.upsert_external_news = original_upsert

        self.assertEqual(result["created"], 1)
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(db.begin_nested_calls, 2)
        self.assertEqual(db.rollback_calls, 0)

    async def test_crawler_status_redis_failure_does_not_fail_sync_response(self):
        original_redis = news_router.redis_client
        original_run_crawler_sync = news_router.run_crawler_sync
        fake_redis = FailingStatusRedis()

        async def fake_run_crawler_sync(*args, **kwargs):
            return {"created": 1, "updated": 0, "failed": [], "categoryHits": {"1": 1}}

        news_router.redis_client = fake_redis
        news_router.run_crawler_sync = fake_run_crawler_sync
        try:
            response = await news_router.sync_crawler_news_handler(
                source="demo",
                limit=1,
                category_id=1,
                db=object(),
            )
        finally:
            news_router.redis_client = original_redis
            news_router.run_crawler_sync = original_run_crawler_sync

        self.assertEqual(response["code"], 200)
        self.assertTrue(fake_redis.status_write_attempted)
        self.assertTrue(fake_redis.lock_released)


if __name__ == "__main__":
    unittest.main()
