import unittest

from app.schemas.interview import InterviewSessionSnapshot, InterviewTurn, JobProfile, ResumeProfile, ResumeProject, SelfIntroduction
from app.services.interview.interview_orchestrator import InterviewOrchestrator


class OpeningQuestionTests(unittest.TestCase):
    def setUp(self):
        self.orchestrator = InterviewOrchestrator("test-model", "test-voice")
        self.details = ["用 LangGraph 组织客服流程的状态流转", "给工具调用增加超时恢复机制"]
        self.project = ResumeProject(name="示例客服", highlights=self.details)
        self.other_project = ResumeProject(name="站点改版", highlights=["用 Vue 重写活动页的表单"])

    def new_session(self, index):
        projects = [self.project] if index % 2 else [self.other_project, self.project]
        return InterviewSessionSnapshot(
            session_id=f"session-{index}",
            resume_profile=ResumeProfile(resume_id=f"reuploaded-{index}", summary="模拟简历", projects=projects),
            job_profile=JobProfile(job_id=f"job-{index}", title="Agent 应用开发", keywords=["LangGraph"]),
        )

    def test_reusing_a_resume_rotates_both_angle_and_detail(self):
        sessions = [self.new_session(index) for index in range(6)]
        prompts = [self.orchestrator.build_opening_prompt(session) for session in sessions]
        self.assertEqual(len({session.opening_question.focus for session in sessions[:5]}), 5)
        self.assertEqual(len(set(prompts)), 6)
        self.assertTrue(all("示例客服" in prompt for prompt in prompts))
        self.assertTrue(all("站点改版" not in prompt and prompt.count("？") == 1 for prompt in prompts))
        for detail in self.details:
            self.assertTrue(any(detail in prompt for prompt in prompts))

    def test_reconnect_preserves_selection_and_follow_up_changes_angle(self):
        session = self.new_session(0)
        prompt = self.orchestrator.build_opening_prompt(session)
        focus = self.orchestrator.focus(session).name
        self.orchestrator.build_opening_prompt(self.new_session(1))
        self.assertEqual(self.orchestrator.build_opening_prompt(session), prompt)
        self.assertNotIn("opening_question", session.model_dump())
        session.turns.append(InterviewTurn(turn_id="turn_1", turn_index=1, question=prompt.splitlines()[-1],
                                           focus=focus, answer="我说明了实际做法。"))
        self.assertNotEqual(self.orchestrator.focus(session).name, focus)

    def test_opening_after_introduction_follows_a_mentioned_resume_project(self):
        session = self.new_session(0)
        session.job_profile.keywords = []
        session.introduction = SelfIntroduction(answer="您好，我主要参与了示例客服项目。")

        spoken = self.orchestrator.build_opening_prompt(session).splitlines()[-1]

        self.assertTrue(spoken.startswith("谢谢你的介绍。"))
        self.assertIn("示例客服", spoken)
        self.assertEqual(spoken.count("？"), 1)

    def test_missing_project_details_use_only_the_project_name_or_general_experience(self):
        session = InterviewSessionSnapshot(
            session_id="title-only",
            resume_profile=ResumeProfile(resume_id="brief", summary="", projects=[ResumeProject(name="简报服务")]),
        )
        prompt = self.orchestrator.build_opening_prompt(session)
        self.assertIn("简报服务", prompt)
        self.assertNotIn("提到「", prompt)
        no_resume = InterviewSessionSnapshot(session_id="no-resume")
        fallback = self.orchestrator.build_opening_prompt(no_resume)
        self.assertEqual(fallback.count("？"), 1)
        self.assertEqual(no_resume.opening_question.context, "")
