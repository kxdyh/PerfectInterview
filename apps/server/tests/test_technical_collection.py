import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.services.questions.bank import QuestionBank
from app.services.questions.technical_collection import (
    TechnicalDocument, collect_technical_documents, extract_technical_questions,
)


class TechnicalCollectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.python = TechnicalDocument("example/repo", "main", "python.md", "Python FAQ", "Python", "backend", "MIT")
        self.redis = TechnicalDocument("example/repo", "main", "redis.md", "Redis FAQ", "Redis", "backend", "MIT")

    def test_only_self_contained_question_headings_are_extracted(self):
        text = (
            "## Python FAQ\n"
            "### ⭐️ Python 生成器为什么能延迟执行？\n"
            "~~~markdown\n### Python 装饰器如何保留函数签名？\n~~~\n"
            "### 下面的 Python 代码会输出什么结果？\n"
            "### Python 生成器为什么能延迟执行？\n"
        )
        questions = extract_technical_questions(self.python, text)
        self.assertEqual([question.text for question in questions], ["Python 生成器为什么能延迟执行？"])

    async def test_collection_uses_tags_and_stores_a_source_with_each_question(self):
        sources = AsyncMock()
        sources.download.return_value = "### Redis 的持久化是怎样工作的？"
        with tempfile.TemporaryDirectory() as directory, patch(
            "app.services.questions.technical_collection.TECHNICAL_DOCUMENTS", (self.python, self.redis),
        ):
            bank = QuestionBank(Path(directory) / "questions.sqlite3")
            bank.initialize()

            reports = await collect_technical_documents(sources, bank, ("Redis",))

            sources.download.assert_awaited_once_with(self.redis.raw_url, 800_000)
            self.assertEqual(reports[0].inserted, 1)
            result = bank.browse(keyword="", domain=None, difficulty=None, page=1, page_size=1, category="technical")
            self.assertEqual(result["items"][0]["source"]["url"], self.redis.source.url)
            self.assertEqual(bank.stats()["questionCounts"], {"interview": 0, "technical": 1})
