import json
import unittest
from unittest.mock import AsyncMock

from app.schemas.interview import InterviewExchange, InterviewTurn
from app.services.interview.conversation import classify_submission


class TechnicalSubmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_technical_question_can_receive_one_gentle_probe(self):
        ai = AsyncMock()
        ai.chat.return_value = json.dumps({"intent": "probe", "focus": "AOF 的记录方式"})
        turn = InterviewTurn(
            turn_id="turn-1",
            turn_index=1,
            stage="technical",
            question="对比 Redis RDB 与 AOF 的持久化方式。",
        )

        decision = await classify_submission(ai, "RDB 会定期生成数据集快照。", turn)

        self.assertEqual(decision.intent, "probe")
        self.assertEqual(decision.focus, "AOF 的记录方式")
        prompt = ai.chat.call_args.args[0][0]["content"]
        self.assertIn("力度比项目深挖轻", prompt)
        self.assertIn("技术面每题最多追问一次", prompt)
        payload = json.loads(ai.chat.call_args.args[0][1]["content"])
        self.assertEqual(payload["stage"], "technical")

    async def test_technical_answer_is_accepted_after_the_follow_up(self):
        ai = AsyncMock()
        ai.chat.return_value = json.dumps({"intent": "probe", "focus": "还需补充 AOF"})
        turn = InterviewTurn(
            turn_id="turn-1",
            turn_index=1,
            stage="technical",
            question="对比 Redis RDB 与 AOF 的持久化方式。",
            exchanges=[InterviewExchange(
                intent="probe",
                candidate="RDB 会定期生成数据集快照。",
                interviewer="AOF 是如何记录写操作的？",
            )],
        )

        decision = await classify_submission(ai, "AOF 会追加记录服务器执行的写命令。", turn)

        self.assertIsNone(decision.intent)

    async def test_project_question_keeps_its_existing_probe_behavior(self):
        ai = AsyncMock()
        ai.chat.return_value = json.dumps({"intent": "probe", "focus": "压测结果"})
        turn = InterviewTurn(
            turn_id="turn-1",
            turn_index=1,
            stage="project",
            question="你如何验证改造后的服务性能？",
        )

        decision = await classify_submission(ai, "我用压测工具验证了接口。", turn)

        self.assertEqual(decision.intent, "probe")
        self.assertEqual(decision.focus, "压测结果")
