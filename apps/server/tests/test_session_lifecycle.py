import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app import main
from app.core.config import settings
from app.schemas.interview import InterviewSessionSnapshot, InterviewTurn, SessionStatus
from app.services.interview.session_store import InterviewSessionStore


class InterviewSessionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_app_restart_restores_a_session_for_api_and_saves_finish_status(self):
        original_bank_path = settings.interview_bank_path
        original_session_path = settings.interview_session_path
        main.session_store.clear()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session_path = root / "sessions.sqlite3"
            repository = InterviewSessionStore(session_path)
            repository.initialize()
            repository.save(InterviewSessionSnapshot(
                session_id="restored-interview",
                status=SessionStatus.IN_PROGRESS,
                turns=[InterviewTurn(
                    turn_id="turn-1",
                    turn_index=1,
                    stage="technical",
                    question="面试官没再往下问，转去问 Python 的生成器如何暂停和恢复？",
                    answer="生成器会保存执行状态，并在下一次迭代时继续运行。",
                )],
            ))
            settings.interview_bank_path = root / "bank.sqlite3"
            settings.interview_session_path = session_path

            try:
                async with main.app.router.lifespan_context(main.app):
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
                    ) as client:
                        ai = AsyncMock()
                        ai.chat.return_value = json.dumps({
                            "strengths": [],
                            "weaknesses": [],
                            "follow_up_suggestions": [],
                            "improved_answer_example": "",
                            "next_training_plan": [],
                            "question_reviews": [{
                                "turn_id": "turn-1",
                                "reference_answer": "yield 暂停生成器并返回值，后续调用 next 或 send 时从暂停位置继续执行。",
                            }],
                        }, ensure_ascii=False)
                        response = await client.get("/api/v1/sessions/restored-interview")
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(
                            response.json()["turns"][0]["question"],
                            "Python 的生成器如何暂停和恢复？",
                        )

                        with patch("app.main.build_dashscope_client", return_value=ai):
                            response = await client.get("/api/v1/sessions/restored-interview/report")
                        self.assertIn("yield", response.json()["question_reviews"][0]["reference_answer"])
                        response = await client.get("/api/v1/sessions/restored-interview")
                        self.assertIn("yield", response.json()["turns"][0]["reference_answer"])

                        response = await client.post("/api/v1/sessions/restored-interview/finish")
                        self.assertEqual(response.json()["status"], "finished")

                restored = repository.load_all()[0]
                self.assertEqual(restored.status, SessionStatus.FINISHED)
                self.assertEqual(restored.turns[0].question, "Python 的生成器如何暂停和恢复？")
                self.assertEqual(restored.turns[0].answer, "生成器会保存执行状态，并在下一次迭代时继续运行。")
                self.assertIn("yield", restored.turns[0].reference_answer)
            finally:
                settings.interview_bank_path = original_bank_path
                settings.interview_session_path = original_session_path
                main.session_store.clear()
