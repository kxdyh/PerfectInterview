import tempfile
import unittest
from pathlib import Path

from app.schemas.interview import (
    InterviewSessionSnapshot, InterviewTurn, OpeningQuestion, SelfIntroduction, SessionStatus, TechnicalQuestion,
)
from app.services.interview.session_store import InterviewSessionStore


class InterviewSessionStoreTests(unittest.TestCase):
    def test_round_trip_preserves_interview_history_and_question_plans(self):
        with tempfile.TemporaryDirectory() as directory:
            repository = InterviewSessionStore(Path(directory) / "sessions.sqlite3")
            repository.initialize()
            session = InterviewSessionSnapshot(
                session_id="interview-1",
                introduction=SelfIntroduction(answer="负责客服项目的工作流和工具调用。"),
                turns=[InterviewTurn(
                    turn_id="turn_1",
                    turn_index=1,
                    question="LangGraph 的状态如何流转？",
                    stage="technical",
                    answer="节点返回的更新会进入共享状态。",
                )],
                technical_questions=[
                    TechnicalQuestion(topic="LangGraph", text="LangGraph 的状态如何流转？"),
                    TechnicalQuestion(topic="Python", text="Python 的生成器如何暂停和恢复？"),
                ],
                opening_question=OpeningQuestion(focus="实现细节", question="如何实现？"),
            )

            repository.save(session)
            restored = repository.load_all()[0]

            self.assertEqual(restored.model_dump(mode="json"), session.model_dump(mode="json"))
            self.assertEqual(restored.technical_questions, session.technical_questions)
            self.assertEqual(restored.opening_question, session.opening_question)

    def test_updates_keep_finished_sessions_available_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            repository = InterviewSessionStore(Path(directory) / "sessions.sqlite3")
            repository.initialize()
            session = InterviewSessionSnapshot(session_id="interview-2")

            repository.save(session)
            session.status = SessionStatus.FINISHED
            session.introduction = SelfIntroduction(skipped=True)
            repository.save(session)

            sessions = repository.load_all()
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0].status.value, "finished")
            self.assertTrue(sessions[0].introduction.skipped)
