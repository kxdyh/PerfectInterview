import json
import unittest
from unittest.mock import AsyncMock

from app.schemas.interview import InterviewSessionSnapshot, InterviewTurn, ResumeProfile, ResumeProject
from app.schemas.report import TurnFeedback
from app.services.qwen.dashscope_client import ModelError
from app.services.report.report_generator import ReportGenerator


class ReportGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_generates_a_reference_answer_for_each_technical_and_project_question(self):
        ai = AsyncMock()
        ai.chat.return_value = json.dumps({
            "strengths": [],
            "weaknesses": [],
            "follow_up_suggestions": [],
            "improved_answer_example": "",
            "next_training_plan": [],
            "question_reviews": [
                {"turn_id": "technical-1", "reference_answer": "LangGraph 通过状态图组织节点，并按边决定后续执行。"},
                {"turn_id": "project-1", "reference_answer": "先说明模块职责和实际取舍，指标缺失处标注待补充。"},
            ],
        }, ensure_ascii=False)
        session = InterviewSessionSnapshot(
            session_id="review-1",
            resume_profile=ResumeProfile(
                resume_id="resume-1",
                summary="使用 LangGraph 构建智能客服工作流。",
                projects=[ResumeProject(name="智能客服", highlights=["用 LangGraph 编排工具调用节点"])],
                technical_stack=["LangGraph"],
            ),
            turns=[
                InterviewTurn(
                    turn_id="technical-1",
                    turn_index=1,
                    stage="technical",
                    question="LangGraph 如何管理工作流状态？",
                    answer="把状态作为节点之间共享的数据。",
                ),
                InterviewTurn(
                    turn_id="project-1",
                    turn_index=2,
                    stage="project",
                    question="为什么选择 LangGraph 编排工具调用？",
                ),
            ],
        )

        report = await ReportGenerator(ai, "test-model").generate(session)

        self.assertEqual(report.answered_count, 1)
        self.assertEqual(
            [item.turn_id for item in report.question_reviews], ["technical-1", "project-1"]
        )
        payload = json.loads(ai.chat.call_args.args[0][1]["content"])
        self.assertIn("用 LangGraph 编排工具调用节点", payload["context"])
        self.assertEqual([item["turn_id"] for item in payload["turns"]], ["technical-1", "project-1"])
        self.assertEqual(payload["turns"][1]["candidate_answer"], "")

    async def test_keeps_existing_feedback_when_the_model_is_unavailable(self):
        ai = AsyncMock()
        ai.chat.side_effect = ModelError("unavailable")
        session = InterviewSessionSnapshot(
            session_id="review-2",
            turns=[InterviewTurn(
                turn_id="technical-1",
                turn_index=1,
                stage="technical",
                question="Redis 如何执行持久化？",
                answer="使用 RDB 快照或 AOF 日志。",
                feedback=TurnFeedback(
                    turn_id="technical-1",
                    summary="回答包含两类常见持久化机制。",
                    improved_answer_example="RDB 保存数据集快照，AOF 记录写命令，两者可按恢复需求选择。",
                ),
            )],
        )

        report = await ReportGenerator(ai, "test-model").generate(session)

        self.assertEqual(report.question_reviews[0].turn_id, "technical-1")
        self.assertIn("RDB", report.question_reviews[0].reference_answer)
