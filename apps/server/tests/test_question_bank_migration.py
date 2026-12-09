import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.services.questions.bank import CommunityQuestion, QuestionBank, SourceArticle


class QuestionBankMigrationTests(unittest.TestCase):
    def test_initialize_cleans_and_deduplicates_legacy_technical_questions(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = QuestionBank(Path(directory) / "questions.sqlite3")
            bank.initialize()
            source = SourceArticle("https://example.org/post", "LangGraph 面试题", "示例来源")
            question = CommunityQuestion("LangGraph 的 StateGraph 怎么定义状态？", "LangGraph", "ai", "basic")
            bank.save(source, "imported", [question], category="technical")
            with closing(sqlite3.connect(bank.path)) as db, db:
                db.execute(
                    "INSERT INTO questions (id, text, topic, domain, difficulty, source_url, category) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        "legacy-question",
                        "面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？",
                        "LangGraph", "ai", "basic", source.url, "technical",
                    ),
                )

            bank.initialize()

            result = bank.browse(
                keyword="StateGraph", domain=None, difficulty=None, page=1, page_size=5, category="technical",
            )
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["text"], "LangGraph 的 StateGraph 怎么定义状态？")
