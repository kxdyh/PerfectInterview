import unittest

from app.services.questions.question_text import clean_question_stem


class QuestionTextTests(unittest.TestCase):
    def test_removes_interviewer_story_and_keeps_the_standalone_question(self):
        self.assertEqual(
            clean_question_stem("面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？"),
            "LangGraph 的 StateGraph 怎么定义状态？",
        )
        self.assertEqual(
            clean_question_stem("下面聊几个技术问题。面试官没再往下问，转去问 LangGraph 的 StateGraph 怎么定义状态？"),
            "LangGraph 的 StateGraph 怎么定义状态？",
        )

    def test_removes_an_interview_prefix_without_losing_the_technology_context(self):
        self.assertEqual(
            clean_question_stem("RAG 中，面试官会问：”向量检索和关键词检索有什么区别？"),
            "向量检索和关键词检索有什么区别？",
        )

    def test_removes_follow_up_labels_and_previous_answer_narration(self):
        self.assertEqual(
            clean_question_stem("高频追问：用户问题连续触发多个工具时，怎么避免工具调用混乱？"),
            "用户问题连续触发多个工具时，怎么避免工具调用混乱？",
        )
        self.assertEqual(
            clean_question_stem("我说了 RAG 流程，他立刻追问：‘Markdown 没标题怎么切分？"),
            "Markdown 没标题怎么切分？",
        )

    def test_drops_question_text_that_is_only_interview_narration(self):
        self.assertEqual(clean_question_stem("面试官没再往下问。"), "")
