import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock

from app.schemas.interview import InterviewSessionSnapshot, JobProfile, ResumeProfile, ResumeProject
from app.services.interview.technical_round import plan_technical_round
from app.services.questions.bank import CommunityQuestion, QuestionBank, SourceArticle
from app.services.questions.technologies import grounded_technologies, interview_technologies


class TechnicalRoundTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bank = QuestionBank(Path(directory.name) / "questions.sqlite3")
        with closing(sqlite3.connect(self.bank.path)) as db, db:
            db.executescript("""
                CREATE TABLE sources (
                    url TEXT PRIMARY KEY, platform TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, read_at TEXT NOT NULL
                );
                CREATE TABLE questions (
                    id TEXT PRIMARY KEY, text TEXT NOT NULL, topic TEXT NOT NULL, domain TEXT NOT NULL,
                    difficulty TEXT NOT NULL, source_url TEXT NOT NULL REFERENCES sources(url)
                );
                INSERT INTO sources VALUES ('https://example.org/post', '社区', '面经', 'imported', '2026-01-01');
                INSERT INTO questions VALUES (
                    'legacy', '如何验证 Redis 缓存方案？', 'Redis 数据结构', 'backend', 'applied', 'https://example.org/post'
                );
            """)
        self.bank.initialize()
        self.source = SourceArticle("https://example.org/redis", "Redis 常见问题", "示例题库", "technical", license="MIT")
        self.questions = [CommunityQuestion(text, "Redis", "backend", "applied") for text in (
            "Redis 的过期机制是怎么工作的？", "Redis 的 RDB 在什么时候生成快照？", "Redis 的 AOF 重写解决什么问题？",
        )]

    async def test_migration_keeps_interview_questions_and_technical_rows_separate(self):
        self.assertEqual(self.bank.save(self.source, "imported", self.questions), 3)
        self.assertEqual(self.bank.save(self.source, "imported", self.questions), 0)
        options = {"keyword": "Redis", "domain": None, "difficulty": None, "page": 1, "page_size": 10}
        technical = self.bank.browse(**options, category="technical")["items"]
        self.assertEqual(len(technical), 3)
        self.assertTrue(all(item["source"]["license"] == "MIT" for item in technical))
        interview = self.bank.browse(**options, category="interview")["items"]
        self.assertEqual([item["id"] for item in interview], ["legacy"])
        self.assertEqual(self.bank.stats()["questionCounts"], {"interview": 1, "technical": 3})
        session = InterviewSessionSnapshot(session_id="room", resume_profile=ResumeProfile(
            resume_id="resume", summary="后端开发", projects=[ResumeProject(name="缓存", highlights=["用 Redis 搭建缓存"])],
        ))
        matches = self.bank.select_project_questions(session, "项目里使用 Redis")
        self.assertEqual([item.source.question_id for item in matches], ["legacy"])

    async def test_difficulty_and_stack_selection_with_only_one_mentioned_technology(self):
        self.bank.save(self.source, "imported", self.questions)
        ai = AsyncMock()
        session = InterviewSessionSnapshot(session_id="room", job_profile=JobProfile(
            job_id="job", title="后端", seniority="middle", keywords=["Redis"],
        ))
        plan = await plan_technical_round(session, self.bank, ai)
        self.assertEqual(len(plan), 3)
        self.assertEqual({item.text for item in plan}, {q.text for q in self.questions})
        self.assertTrue(all(item.source and item.source.topic == "Redis" for item in plan))
        ai.chat.assert_not_awaited()

    async def test_unknown_stack_fill_and_reject_unrelated_generated_question(self):
        session = InterviewSessionSnapshot(
            session_id="room",
            resume_profile=ResumeProfile(resume_id="resume", summary="", technical_stack=["LangGraph", "Falcon"]),
            job_profile=JobProfile(job_id="job", title="Agent 应用开发", technical_stack=["Python", "LangGraph"]),
        )
        self.assertEqual(interview_technologies(session), ["LangGraph", "Python", "Falcon"])
        ai = AsyncMock()
        ai.chat.return_value = """{"questions":[
            {"slot":0,"question":"LangGraph 的检查点在什么时候保存？"},
            {"slot":1,"question":"Python 怎么连接简历里使用的 Redis？"},
            {"slot":2,"question":"Falcon 如何选择处理请求的资源？"}
        ]}"""
        plan = await plan_technical_round(session, self.bank, ai)
        self.assertEqual([item.topic for item in plan], ["LangGraph", "Python", "Falcon"])
        self.assertTrue(all(item.source is None for item in plan))
        self.assertIn("检查点", plan[0].text)
        self.assertNotIn("Redis", plan[1].text)
        self.assertIn("请求", plan[2].text)

    async def test_no_technology_does_not_ask_an_unrelated_question(self):
        ai = AsyncMock()
        session = InterviewSessionSnapshot(
            session_id="room", job_profile=JobProfile(job_id="job", title="后端", keywords=["沟通协作"]),
        )
        self.assertEqual(await plan_technical_round(session, self.bank, ai), [])
        ai.chat.assert_not_awaited()

    def test_technical_stack_is_grounded_in_original_document(self):
        names = grounded_technologies(["Falcon", "MySQL", "Python"], "用 Python 和 Falcon 编写接口，维护 Vue.js 页面。")
        self.assertEqual(set(names), {"Python", "Falcon", "Vue"})
