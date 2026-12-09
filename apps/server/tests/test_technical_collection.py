import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.services.questions.bank import CommunityQuestion, QuestionBank, SourceArticle
from app.services.questions.collector import Page
from app.services.questions.source_types import community_candidate
from app.services.questions.technical_collection import (
    TechnicalDiscovery, TechnicalDocument, collect_technical_communities, collect_technical_documents,
    extract_community_questions, extract_technical_questions,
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

    def test_community_questions_use_their_own_technology_and_drop_project_followups(self):
        article = SourceArticle("https://www.nowcoder.com/discuss/123", "Agent 后端面经", "牛客网")
        page = Page(article, (
            "1 Redis 的 RDB 与 AOF 有什么区别？\n"
            "2 你们用 Redis 遇到过哪些问题？\n"
            "3 这个项目为什么用 Redis？\n"
            "4 死锁的条件是什么？\n"
            "5 MySQL 的索引为什么采用 B+ 树？\n"
            "6 下面的 Redis 示例返回什么？\n"
            "7 RAG 为什么需要重排序？\n"
            "8 点击 Redis 链接获取资料，了解 Redis 为什么快？"
        ))
        questions = extract_community_questions(page, ("数据库",))
        self.assertEqual([(item.topic, item.text) for item in questions], [
            ("Redis", "Redis 的 RDB 与 AOF 有什么区别？"),
            ("MySQL", "MySQL 的索引为什么采用 B+ 树？"),
        ])

    def test_community_questions_remove_interview_narration_before_classifying_them(self):
        article = SourceArticle("https://juejin.cn/post/123", "LangGraph 面试题整理", "掘金")
        page = Page(article, "面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？")

        questions = extract_community_questions(page, ("LangGraph",))

        self.assertEqual([item.text for item in questions], ["LangGraph 的 StateGraph 怎么定义状态？"])

    async def test_community_collection_rewrites_extracted_questions_with_the_model(self):
        sources = AsyncMock()
        sources.stopped = {}
        candidate = community_candidate("https://segmentfault.com/a/456", title="LangGraph 面试题整理")
        source = SourceArticle(candidate.url, candidate.title, candidate.platform)
        sources.read_technical.return_value = Page(
            source, "面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？"
        )
        ai = AsyncMock()
        ai.api_key = "test-key"
        ai.chat.return_value = (
            '{"questions":[{"text":"LangGraph 的 StateGraph 如何管理共享状态？",'
            '"topic":"LangGraph","difficulty":"basic"}]}'
        )

        async def discover(discovery):
            discovery.push([candidate])

        with tempfile.TemporaryDirectory() as directory, patch.object(TechnicalDiscovery, "discover", discover):
            bank = QuestionBank(Path(directory) / "questions.sqlite3")
            bank.initialize()

            await collect_technical_communities(
                sources, bank, ("LangGraph",), ai=ai, limit=1, recheck=False, on_progress=lambda _: None,
            )

            result = bank.browse(keyword="StateGraph", domain=None, difficulty=None, page=1, page_size=5, category="technical")

        self.assertEqual([item["text"] for item in result["items"]], ["LangGraph 的 StateGraph 如何管理共享状态？"])
        submitted_material = ai.chat.call_args.args[0][1]["content"]
        self.assertIn("LangGraph 的 StateGraph 怎么定义状态？", submitted_material)
        self.assertNotIn("面试官没再往下问", submitted_material)

    async def test_community_collection_retries_without_saving_when_rewrite_model_is_missing(self):
        sources = AsyncMock()
        sources.stopped = {}
        candidate = community_candidate("https://segmentfault.com/a/457", title="LangGraph 面试题整理")
        source = SourceArticle(candidate.url, candidate.title, candidate.platform)
        sources.read_technical.return_value = Page(
            source, "面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？"
        )

        async def discover(discovery):
            discovery.push([candidate])

        with tempfile.TemporaryDirectory() as directory, patch.object(TechnicalDiscovery, "discover", discover):
            bank = QuestionBank(Path(directory) / "questions.sqlite3")
            bank.initialize()

            reports = await collect_technical_communities(
                sources, bank, ("LangGraph",), limit=1, recheck=False, on_progress=lambda _: None,
            )

            result = bank.browse(
                keyword="", domain=None, difficulty=None, page=1, page_size=5, category="technical",
            )

        self.assertEqual(result["items"], [])
        self.assertEqual(sum(entry.pending for entry in reports), 1)
        self.assertTrue(any("配置百炼 API Key" in entry.note for entry in reports))

    def test_cleaned_question_keeps_technology_context_lost_with_the_interview_narration(self):
        article = SourceArticle("https://juejin.cn/post/789", "RAG 面试题整理", "掘金")
        page = Page(article, "RAG 中，面试官会问：”向量检索和关键词检索有什么区别？")

        questions = extract_community_questions(page, ("RAG",))

        self.assertEqual([item.text for item in questions], ["RAG 中，向量检索和关键词检索有什么区别？"])

    async def test_community_queue_reuses_articles_and_resumes_without_duplicates(self):
        sources = AsyncMock()
        sources.stopped = {}
        original = SourceArticle("https://www.nowcoder.com/discuss/123", "Redis 面经", "牛客网", "interview")
        discovered = community_candidate("https://segmentfault.com/a/456", title="Redis 面试题汇总")

        async def discover(discovery):
            discovery.push([discovered])

        async def read(candidate):
            source = SourceArticle(candidate.url, candidate.title, candidate.platform)
            stem = "Redis 的持久化有哪些方式？" if candidate.url == original.url else "Redis 的事务如何执行？"
            return Page(source, stem)

        sources.read_technical.side_effect = read
        ai = AsyncMock()
        ai.api_key = "test-key"

        async def rewrite(messages, **kwargs):
            material = json.loads(messages[1]["content"])["material"]
            if "持久化" in material:
                text = "Redis 的 RDB 与 AOF 在数据恢复上有什么区别？"
            else:
                text = "Redis 事务里的多条命令如何依次执行？"
            return json.dumps({"questions": [{"text": text, "topic": "Redis", "difficulty": "basic"}]})

        ai.chat.side_effect = rewrite
        with tempfile.TemporaryDirectory() as directory, patch.object(TechnicalDiscovery, "discover", discover):
            bank = QuestionBank(Path(directory) / "questions.sqlite3")
            bank.initialize()
            bank.save(original, "imported", [CommunityQuestion("Redis 的持久化有哪些方式？", "Redis", "backend", "basic")])

            for limit, expected in ((1, 1), (1, 2), (8, 2)):
                reports = await collect_technical_communities(
                    sources, bank, ("Redis",), ai=ai, limit=limit, recheck=False, on_progress=lambda _: None,
                )
                self.assertEqual(bank.stats()["questionCounts"], {"interview": 1, "technical": expected})
                self.assertEqual(sum(entry.pending for entry in reports), 2 - expected)
            self.assertEqual(sources.read_technical.await_count, 2)
            result = bank.browse(keyword="", domain=None, difficulty=None, page=1, page_size=5, category="interview")
            self.assertEqual(result["items"][0]["source"]["kind"], "interview")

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
