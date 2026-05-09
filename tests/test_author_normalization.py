import unittest

from services import crawler_service, news_service


class AuthorNormalizationTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
