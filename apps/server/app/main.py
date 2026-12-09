import asyncio
import re
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import unquote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.core.config import PROJECT_ROOT, settings
from app.schemas.interview import (
    AnswerAudioMetrics,
    CreateSessionRequest,
    InterviewExchange,
    InterviewSessionSnapshot,
    InterviewTurn,
    JobAnalysisRequest,
    SelfIntroduction,
    SessionStatus,
    TechnicalQuestion,
)
from app.services.intake.document_text_extractor import MAX_RESUME_BYTES
from app.services.intake.profile_analysis_service import ProfileAnalysisService
from app.services.interview.answer_evaluator import AnswerEvaluator, EvaluationError
from app.services.interview.conversation import classify_submission, conversation_intent
from app.services.interview.dashscope_realtime_adapter import DashScopeRealtimeAdapter, RealtimeError
from app.services.interview.interview_orchestrator import InterviewOrchestrator
from app.services.interview.realtime_session_service import RealtimeSessionService
from app.services.interview.session_store import InterviewSessionStore
from app.services.interview.technical_round import plan_technical_round
from app.services.qwen.dashscope_client import DashScopeClient, ModelError
from app.services.questions.automation import QuestionBankAutomation
from app.services.questions.bank import Difficulty, QuestionBank, QuestionCategory, QuestionMatch
from app.services.questions.question_text import clean_question_stem
from app.services.report.report_generator import ReportGenerator

# FastAPI 应用入口。
# 你可以把这个文件理解成“后端总装配台”：
# - 在这里注册 REST / WebSocket 路由
# - 在这里把各种 service 组装起来
# - 在内存中维护当前会话，并同步持久化到本地 SQLite
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(timeout=40, limits=httpx.Limits(max_keepalive_connections=12)) as http:
        app.state.http = http
        app.state.interview_orchestrator = InterviewOrchestrator(
            realtime_model=settings.dashscope_realtime_model,
            realtime_voice=settings.realtime_voice,
        )
        app.state.question_bank = QuestionBank(settings.interview_bank_path)
        await asyncio.to_thread(app.state.question_bank.initialize)
        app.state.question_automation = QuestionBankAutomation(
            app.state.question_bank,
            PROJECT_ROOT / "apps" / "server" / "sync_interview_bank.py",
            PROJECT_ROOT,
        )
        app.state.session_repository = InterviewSessionStore(settings.interview_session_path)
        await asyncio.to_thread(app.state.session_repository.initialize)
        restored_sessions = await asyncio.to_thread(app.state.session_repository.load_all)
        for session in restored_sessions:
            changed = False
            for turn in [*session.turns, session.current_turn]:
                if turn is None or turn.stage != "technical":
                    continue
                question = clean_question_stem(turn.question)
                if question and question != turn.question:
                    turn.question = question
                    changed = True
            if changed:
                await asyncio.to_thread(app.state.session_repository.save, session)
        session_store.update({session.session_id: session for session in restored_sessions})
        await app.state.question_automation.start()
        try:
            yield
        finally:
            await app.state.question_automation.stop()


app = FastAPI(title=settings.app_name, lifespan=lifespan)


# 允许前端从不同端口访问当前服务。
# 这是本地开发时最常见的需求：
# - 前端可能跑在 8080
# - 后端跑在 3001
allowed_origins = [
    origin.strip()
    for origin in settings.app_allowed_origins.split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins or ["*"],
    allow_origin_regex=settings.app_allowed_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# 这里先用一个最简单的内存字典保存会话。
# 这是 Demo 阶段最容易理解、最方便调试的方案。
# 后面如果你要做正式版，可以把它替换成 Redis + PostgreSQL。
session_store: dict[str, InterviewSessionSnapshot] = {}
active_rooms: set[str] = set()
pending_evaluations: dict[str, set[asyncio.Task[None]]] = {}


def persist_session(session: InterviewSessionSnapshot) -> None:
    repository = getattr(app.state, "session_repository", None)
    if repository is not None:
        repository.save(session)


class QuestionBankTagRequest(BaseModel):
    tag: str = Field(min_length=1, max_length=48)


class QuestionBankAutomationRequest(BaseModel):
    enabled: bool | None = None
    daily_time: str | None = Field(default=None, alias="dailyTime")


def build_dashscope_client() -> DashScopeClient:
    """
    统一构建文本模型客户端。

    这样别的 service 就不需要反复关心：
    - api key
    - base url
    - chat model
    """

    return DashScopeClient(
        api_key=settings.dashscope_api_key,
        base_url=settings.chat_endpoint,
        chat_model=settings.dashscope_chat_model,
        http=app.state.http,
    )


def build_profile_analysis_service() -> ProfileAnalysisService:
    """
    intake 层的组装函数。

    这个 service 负责两类“进入系统前”的解析：
    - 简历上传解析
    - JD 文本解析
    """

    return ProfileAnalysisService(ai_client=build_dashscope_client(), ocr_model=settings.dashscope_ocr_model)


@app.get("/")
async def index() -> dict[str, Any]:
    """
    一个简单的首页说明接口。
    """

    return {
        "name": settings.app_name,
        "status": "running",
        "docsUrl": "/docs",
        "healthUrl": "/healthz",
    }


@app.get("/healthz")
async def healthcheck() -> dict[str, str]:
    """
    健康检查接口。

    当你只想快速确认服务是不是启动成功时，
    访问这个接口最方便。
    """

    return {"status": "ok"}


@app.get("/api/v1/question-bank")
async def question_bank_stats() -> dict[str, Any]:
    result = await asyncio.to_thread(app.state.question_bank.stats)
    result["automation"] = app.state.question_automation.status()
    return result


@app.get("/api/v1/question-bank/questions")
async def browse_question_bank(
    q: str = Query(default="", max_length=100),
    domain: str | None = Query(default=None, max_length=32),
    difficulty: Difficulty | None = None,
    category: QuestionCategory | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=50),
) -> dict[str, Any]:
    return await asyncio.to_thread(
        app.state.question_bank.browse, keyword=q, domain=domain, difficulty=difficulty,
        category=category, page=page, page_size=page_size,
    )


@app.post("/api/v1/question-bank/tags")
async def add_question_bank_tag(request: QuestionBankTagRequest) -> dict[str, Any]:
    try:
        tags = await asyncio.to_thread(app.state.question_bank.add_tag, request.tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    app.state.question_automation.wake()
    return {"tags": tags}


@app.delete("/api/v1/question-bank/tags")
async def delete_question_bank_tag(tag: str) -> dict[str, Any]:
    tags = await asyncio.to_thread(app.state.question_bank.remove_tag, tag)
    app.state.question_automation.wake()
    return {"tags": tags}


@app.post("/api/v1/question-bank/sync")
async def sync_question_bank(category: QuestionCategory | None = None) -> dict[str, Any]:
    return app.state.question_automation.trigger(category)


@app.post("/api/v1/question-bank/automation")
async def update_question_bank_automation(request: QuestionBankAutomationRequest) -> dict[str, Any]:
    try:
        config = await asyncio.to_thread(
            app.state.question_bank.set_automation_settings,
            enabled=request.enabled,
            daily_time=request.daily_time,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    app.state.question_automation.wake()
    return app.state.question_automation.status() | config


@app.post("/api/v1/resumes/analyze")
async def analyze_resume(request: Request) -> dict[str, Any]:
    """
    简历上传解析接口。

    这里刻意没有使用 multipart/form-data，
    而是直接读取原始请求体，原因是：
    - 这样可以避免当前环境还没装 python-multipart 时接口直接起不来
    - 前端只要把文件二进制直接 POST 过来即可

    约定：
    - 请求体 body: 文件字节流
    - 请求头 X-Filename: 原始文件名
    - Content-Type: 浏览器自动带上的文件类型
    """

    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_RESUME_BYTES:
            raise HTTPException(status_code=413, detail="简历超过 20 MB，请压缩后重新上传。")
        data.extend(chunk)
    file_bytes = bytes(data)
    # 中文文件名最稳的方式是走 query 参数，因为浏览器对 header 值限制更严格。
    # 这里优先读取 ?filename=...，再兼容旧版 header 方案。
    filename = request.query_params.get("filename", "").strip()
    if not filename:
        encoded_filename = request.headers.get("x-filename-encoded", "").strip()
        filename = unquote(encoded_filename) if encoded_filename else request.headers.get("x-filename", "resume.txt")
    content_type = request.headers.get("content-type", "application/octet-stream")

    if not file_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空。")

    analyzer = build_profile_analysis_service()

    try:
        result = await analyzer.analyze_resume(
            filename=filename,
            content_type=content_type,
            file_bytes=file_bytes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "resumeProfile": result.resume_profile.model_dump(mode="json"),
        "extractedTextPreview": result.extracted_text_preview,
        "warnings": result.warnings,
        "suggestedJobProfile": result.suggested_job_profile.model_dump(mode="json") if result.suggested_job_profile else None,
    }


@app.post("/api/v1/jobs/analyze")
async def analyze_job(payload: JobAnalysisRequest) -> dict[str, Any]:
    """
    JD 文本解析接口。
    """

    analyzer = build_profile_analysis_service()

    try:
        result = await analyzer.analyze_job_text(payload.job_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "jobProfile": result.job_profile.model_dump(mode="json"),
        "normalizedTextPreview": result.normalized_text_preview,
        "warnings": result.warnings,
    }


@app.post("/api/v1/sessions")
async def create_session(payload: CreateSessionRequest) -> dict[str, Any]:
    """
    创建面试会话。

    前端一般会在这一步把：
    - resume_profile
    - job_profile
    一起带进来。
    """

    snapshot = InterviewSessionSnapshot(
        session_id=payload.session_id,
        resume_profile=payload.resume_profile,
        job_profile=payload.job_profile,
    )
    session_store[snapshot.session_id] = snapshot
    persist_session(snapshot)
    return {"sessionId": snapshot.session_id, "status": snapshot.status.value}


@app.get("/api/v1/sessions")
async def list_sessions() -> dict[str, list[dict[str, Any]]]:
    """
    列出当前可用的所有会话。
    """

    return {
        "sessions": [
            {
                "sessionId": session.session_id,
                "status": session.status.value,
                "turnCount": len(session.turns),
            }
            for session in session_store.values()
        ]
    }


@app.get("/api/v1/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, Any]:
    """
    获取单个会话详情。
    """

    session = session_store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session.model_dump(mode="json")


@app.get("/api/v1/sessions/{session_id}/report")
async def get_session_report(session_id: str) -> dict[str, Any]:
    """
    生成单场面试的复盘报告。
    """

    session = session_store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    tasks = tuple(pending_evaluations.get(session_id, ()))
    if tasks:
        await asyncio.wait(tasks, timeout=40)
    report_generator = ReportGenerator(build_dashscope_client(), settings.dashscope_evaluation_model)
    report = await report_generator.generate(session.model_copy(deep=True))
    reference_answers = {item.turn_id: item.reference_answer for item in report.question_reviews}
    changed = False
    for turn in session.turns:
        if not turn.reference_answer and reference_answers.get(turn.turn_id):
            turn.reference_answer = reference_answers[turn.turn_id]
            changed = True
    if changed:
        persist_session(session)
    return report.model_dump(mode="json")


@app.post("/api/v1/sessions/{session_id}/finish")
async def finish_session(session_id: str) -> dict[str, str]:
    session = session_store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="找不到这一场面试。")
    session.status = SessionStatus.FINISHED
    persist_session(session)
    return {"sessionId": session_id, "status": session.status.value}


@app.websocket("/ws/interview/{session_id}")
async def interview_room(websocket: WebSocket, session_id: str) -> None:
    """
    实时面试房间的 WebSocket 入口。

    这是整套 Realtime 语音链路的关键入口：
    - 浏览器连到这里
    - 这里再桥接到 DashScope Realtime
    """

    origin = websocket.headers.get("origin")
    if origin and origin not in allowed_origins and not re.fullmatch(settings.app_allowed_origin_regex, origin):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    if session_id in active_rooms:
        await websocket.send_json(
            {
                "type": "provider.error",
                "sessionId": session_id,
                "message": "这个面试房间已在另一个页面连接。",
                "retryable": True,
                "fatal": True,
            }
        )
        await websocket.close(code=1008)
        return

    session = session_store.setdefault(session_id, InterviewSessionSnapshot(session_id=session_id))
    persist_session(session)
    if session.status == SessionStatus.FINISHED:
        await websocket.send_json({
            "type": "provider.error", "sessionId": session_id, "message": "本场面试已结束，请打开复盘。",
            "retryable": False, "fatal": True,
        })
        await websocket.close(code=1008)
        return
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    answers: asyncio.Queue[tuple[dict[str, Any], AnswerAudioMetrics | None, float, float]] = asyncio.Queue()
    committed_at: float | None = None
    audio_metrics: AnswerAudioMetrics | None = None
    follow_up_timing: tuple[str, float, float, float] | None = None
    timed_response_id: str | None = None
    spoken_text = ""
    planned_project: QuestionMatch | None = None
    planned_technical: TechnicalQuestion | None = None
    exchange: InterviewExchange | None = None
    introduction_ready = False

    async def send_next_question(answer: str = "") -> None:
        nonlocal planned_project, planned_technical
        bank = app.state.question_bank
        if not session.project_turns:
            if session.technical_questions is None:
                session.technical_questions = await plan_technical_round(session, bank, dashscope_client)
                persist_session(session)
            if session.status == SessionStatus.FINISHED:
                return
            next_index = len(session.turns)
            if next_index < len(session.technical_questions):
                planned_technical = session.technical_questions[next_index]
                await realtime_service.ask_technical_question(session, planned_technical, first=next_index == 0)
            else:
                await realtime_service.start_opening_question(session)
            return
        try:
            candidates = await asyncio.to_thread(bank.select_project_questions, session, answer)
        except (sqlite3.Error, OSError):
            candidates = []
        planned_project = await orchestrator.adapt_project_question(dashscope_client, session, candidates, answer)
        if session.status == SessionStatus.FINISHED:
            return
        if planned_project is None:
            await realtime_service.ask_next_question(session, answer)
        else:
            await realtime_service.ask_community_question(session, planned_project.text)

    async def evaluate(turn: InterviewTurn) -> None:
        try:
            score, feedback = await evaluator.evaluate(session, turn)
        except (ModelError, EvaluationError) as exc:
            emit({"type": "turn.evaluation.failed", "sessionId": session_id, "turnId": turn.turn_id, "message": str(exc)})
            return
        turn.score_card = score
        turn.feedback = feedback
        persist_session(session)
        emit({
            "type": "score.updated", "sessionId": session_id, "turnId": turn.turn_id,
            "scoreCard": {
                "completeness": score.completeness, "star": score.star, "jobMatch": score.job_match,
                "clarity": score.clarity, "technicalAccuracy": score.technical_accuracy,
                "summary": score.summary, "starMissing": score.star_missing,
                "improvementTips": score.improvement_tips, "evidence": [item.model_dump() for item in score.evidence],
                "rubricVersion": score.rubric_version,
            },
            "audioMetrics": turn.audio_metrics.model_dump() if turn.audio_metrics else None,
        })
        emit({
            "type": "turn.feedback.generated", "sessionId": session_id, "turnId": turn.turn_id,
            "feedback": {
                "summary": feedback.summary, "strengths": feedback.strengths, "weakPoints": feedback.weak_points,
                "nextTrainingPlan": feedback.next_training_plan, "improvedAnswerExample": feedback.improved_answer_example,
            },
        })

    def start_evaluation(turn: InterviewTurn) -> None:
        emit({"type": "turn.evaluation.started", "sessionId": session_id, "turnId": turn.turn_id})
        tasks = pending_evaluations.setdefault(session_id, set())
        task = asyncio.create_task(evaluate(turn))
        tasks.add(task)

        def remove_finished(completed: asyncio.Task[None]) -> None:
            tasks.discard(completed)
            if not tasks:
                pending_evaluations.pop(session_id, None)
            if not completed.cancelled() and completed.exception():
                emit({
                    "type": "turn.evaluation.failed", "sessionId": session_id,
                    "turnId": turn.turn_id, "message": "本轮评估暂时不可用。",
                })

        task.add_done_callback(remove_finished)

    async def process_answers() -> None:
        nonlocal exchange, follow_up_timing, spoken_text
        while True:
            transcript, metrics, submitted, transcribed = await answers.get()
            if session.status == SessionStatus.FINISHED:
                return
            answer = transcript["text"]
            if transcript.get("stage") == "introduction":
                introduction = session.introduction
                if introduction is None or not session.awaiting_introduction:
                    continue
                intent = conversation_intent(answer) if re.search(r"[^\W_]", answer) else "unclear"
                transcript["intent"] = intent
                if intent is None:
                    introduction.answer = answer
                    persist_session(session)
                outgoing.put_nowait(transcript)
                if intent is None:
                    try:
                        await send_next_question()
                    except (RealtimeError, OSError) as exc:
                        emit_error(str(exc))
                continue
            turn = session.current_turn
            if turn is None or turn.answer is not None or exchange is not None:
                emit_error("请在面试官提出下一题后再提交回答。")
                continue
            decision = await classify_submission(dashscope_client, answer, turn)
            intent = decision.intent
            if session.status == SessionStatus.FINISHED:
                return
            transcript.update(turnId=turn.turn_id, intent=intent)
            outgoing.put_nowait(transcript)
            if intent in (None, "probe") and metrics:
                previous = turn.audio_metrics
                if previous:
                    metrics.duration_seconds = round(previous.duration_seconds + metrics.duration_seconds, 2)
                    metrics.voiced_seconds = round(previous.voiced_seconds + metrics.voiced_seconds, 2)
                    metrics.pause_count += previous.pause_count
                turn.audio_metrics = metrics
            if intent:
                exchange = InterviewExchange(intent=intent, candidate=answer)
                turn.exchanges.append(exchange)
                persist_session(session)
                spoken_text = ""
                try:
                    await realtime_service.reply_to_exchange(session, turn, exchange, decision.focus)
                except (RealtimeError, OSError) as exc:
                    exchange = None
                    emit_error(str(exc))
                continue

            fragments = [item.candidate for item in turn.exchanges if item.intent == "probe"]
            turn.answer = "\n".join([*fragments, answer])
            if turn.audio_metrics and turn.audio_metrics.voiced_seconds >= 1:
                units = len(re.findall(r"[^\W_]", turn.answer))
                turn.audio_metrics.characters_per_minute = round(units * 60 / turn.audio_metrics.voiced_seconds)
            session.last_processed_transcript = turn.answer

            persist_session(session)
            start_evaluation(turn)
            follow_up_timing = (turn.turn_id, submitted, transcribed, perf_counter())
            try:
                await send_next_question(turn.answer)
            except (RealtimeError, OSError) as exc:
                follow_up_timing = None
                emit_error(str(exc))

    def emit(event: dict[str, Any]) -> None:
        nonlocal committed_at, audio_metrics, exchange, follow_up_timing, spoken_text, timed_response_id
        nonlocal planned_project, planned_technical, introduction_ready
        event_type = event["type"]
        if event_type == "session.connected":
            session.status = SessionStatus.IN_PROGRESS
            event["introductionPending"] = session.awaiting_introduction
            if session.awaiting_introduction:
                event["stage"] = "introduction"
            elif session.current_turn:
                event["stage"] = session.current_turn.stage
            else:
                event["stage"] = "project" if session.technical_questions == [] else "technical"
            if session.introduction and session.introduction.answer:
                event["introductionAnswer"] = session.introduction.answer
            if session.introduction and session.introduction.skipped:
                event["introductionSkipped"] = True
        elif event_type == "assistant.response.created":
            spoken_text = ""
            timed_response_id = event.get("turnId") if follow_up_timing else None
        elif event_type == "assistant.transcript.delta":
            spoken_text += event["delta"]
        elif event_type == "interrupt.confirmed":
            if exchange is not None:
                emit({"type": "interviewer.replied", "sessionId": session_id, "text": spoken_text})
            elif event.get("purpose") == "introduction":
                emit({"type": "interviewer.introduction", "sessionId": session_id})
            elif session.current_turn is None or session.current_turn.answer is not None:
                text = planned_technical.text if planned_technical else spoken_text
                emit({"type": "interviewer.question", "sessionId": session_id, "text": text})
        elif event_type == "assistant.exchange.done":
            if exchange is not None:
                emit({"type": "interviewer.replied", "sessionId": session_id, "text": spoken_text})
            return
        elif event_type == "interviewer.replied":
            if exchange is None or session.current_turn is None:
                return
            exchange.interviewer = str(event.get("text") or "").strip() or None
            event.update(turnId=session.current_turn.turn_id, intent=exchange.intent, text=exchange.interviewer or "")
            exchange = None
        elif event_type == "provider.error":
            exchange = None
            if not session.project_turns and not session.awaiting_introduction and (
                session.current_turn is None or session.current_turn.answer is not None
            ):
                event["fatal"] = True
        elif event_type == "interviewer.introduction":
            if not session.awaiting_introduction or session.introduction is None or introduction_ready:
                return
            introduction_ready = True
            event["text"] = session.introduction.prompt
        elif event_type == "interviewer.question":
            question = str(event.get("text") or "").strip()
            if not question or session.awaiting_introduction:
                return
            if planned_technical:
                question = planned_technical.text
            if session.current_turn is None or session.current_turn.answer is not None:
                focus = orchestrator.focus(session)
                if planned_technical:
                    source = planned_technical.source
                    focus_name = planned_technical.topic
                    reason = "匹配简历或 JD 中的技术栈。"
                else:
                    source = planned_project.source if planned_project and planned_project.matches_spoken(question) else None
                    focus_name = source.topic if source else focus.name
                    reason = "结合简历项目的具体做法改编社区面经考点。" if source else focus.instructions
                session.current_turn = InterviewTurn(
                    turn_id=f"turn_{len(session.turns) + 1}",
                    turn_index=len(session.turns) + 1,
                    question=question,
                    stage="technical" if planned_technical else "project",
                    focus=focus_name,
                    follow_up_reason=reason,
                    community_source=source,
                )
                planned_project = planned_technical = None
                session.turns.append(session.current_turn)
            event.update(
                turnId=session.current_turn.turn_id,
                turnIndex=session.current_turn.turn_index,
                stage=session.current_turn.stage,
                technicalSkipped=session.current_turn.turn_index == 1 and session.technical_questions == [],
                focus=session.current_turn.focus,
                text=session.current_turn.question,
                activeQuestion=session.current_turn.active_question,
                communitySource=(
                    session.current_turn.community_source.model_dump(by_alias=True) if session.current_turn.community_source else None
                ),
            )
        elif event_type == "answer.committed":
            committed_at = perf_counter()
            audio_metrics = AnswerAudioMetrics.model_validate(event["audioMetrics"])
        elif event_type == "transcript.partial":
            if session.current_turn is None and session.introduction and session.introduction.skipped:
                return
        elif event_type == "transcript.final":
            answer = str(event.get("text") or "").strip()
            submitted, metrics = committed_at, audio_metrics
            committed_at = None
            audio_metrics = None
            if session.awaiting_introduction:
                if submitted is None:
                    return
                event["stage"] = "introduction"
            if submitted is not None and not event.get("failed"):
                event["text"] = answer
                answers.put_nowait((event, metrics, submitted, perf_counter()))
                return
        elif event_type == "assistant.audio.delta" and follow_up_timing and event.get("turnId") == timed_response_id:
            turn_id, submitted, transcribed, started = follow_up_timing
            follow_up_timing = None
            now = perf_counter()
            outgoing.put_nowait({
                "type": "turn.latency", "sessionId": session_id, "turnId": turn_id,
                "latency": {
                    "commitToTranscriptMs": round((transcribed - submitted) * 1000),
                    "transcriptToRequestMs": round((started - transcribed) * 1000),
                    "commitToFirstAudioMs": round((now - submitted) * 1000),
                },
            })
        if event_type in {
            "session.connected", "introduction.skipped", "interviewer.introduction", "interviewer.question",
            "interviewer.replied", "score.updated", "turn.feedback.generated",
        }:
            persist_session(session)
        outgoing.put_nowait(event)

    def emit_error(message: str) -> None:
        emit({"type": "provider.error", "sessionId": session_id, "message": message, "retryable": True})

    async def send_events() -> None:
        while True:
            event = await outgoing.get()
            await websocket.send_json(event)
            if event.get("fatal"):
                await websocket.close(code=1011)
                return

    async def receive_events() -> None:
        while True:
            payload = await websocket.receive_json()
            if not isinstance(payload, dict):
                continue
            payload["sessionId"] = session_id
            event_type = payload.get("type")
            if event_type == "answer.commit":
                if session.awaiting_introduction and not introduction_ready:
                    emit_error("请等面试官邀请你自我介绍后再提交录音。")
                    continue
                if not session.awaiting_introduction and (session.current_turn is None or session.current_turn.answer is not None):
                    emit_error("请等面试官提出下一题后再提交回答。")
                    continue
            try:
                if event_type == "introduction.skip":
                    if (
                        session.status == SessionStatus.FINISHED
                        or not session.awaiting_introduction
                        or committed_at is not None
                    ):
                        continue
                    session.introduction = session.introduction or SelfIntroduction()
                    session.introduction.skipped = True
                    emit({"type": "introduction.skipped", "sessionId": session_id})
                    if await realtime_adapter.skip_introduction(session_id):
                        await send_next_question()
                else:
                    await realtime_service.handle_client_event(payload)
            except (RealtimeError, OSError) as exc:
                emit_error(str(exc))

    # 下面开始组装“实时面试房间”所需的核心对象。
    dashscope_client = build_dashscope_client()
    orchestrator = app.state.interview_orchestrator
    realtime_adapter = DashScopeRealtimeAdapter(
        api_key=settings.dashscope_api_key,
        realtime_url=settings.realtime_endpoint,
        emitter=emit,
    )
    realtime_service = RealtimeSessionService(
        orchestrator=orchestrator,
        adapter=realtime_adapter,
    )
    evaluator = AnswerEvaluator(dashscope_client, settings.dashscope_evaluation_model)

    active_rooms.add(session_id)
    try:
        await realtime_service.start_realtime_interview(session)
        if session.awaiting_introduction:
            session.introduction = session.introduction or SelfIntroduction()
            persist_session(session)
            await realtime_service.start_introduction(session_id, session.introduction.prompt)
        elif session.current_turn and session.current_turn.answer:
            await send_next_question(session.current_turn.answer)
        elif session.current_turn:
            await realtime_service.create_follow_up_question(session, session.current_turn.active_question)
        else:
            await send_next_question()

        tasks = [asyncio.create_task(run()) for run in (send_events, receive_events, process_answers)]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        message = str(exc) if isinstance(exc, RealtimeError) else "实时面试连接失败，请检查网络后重新连接。"
        with suppress(WebSocketDisconnect, RuntimeError):
            await websocket.send_json(
                {
                    "type": "provider.error",
                    "sessionId": session_id,
                    "message": message,
                    "retryable": True,
                    "fatal": True,
                }
            )
            await websocket.close(code=1011)
    finally:
        active_rooms.discard(session_id)
        await realtime_service.stop_realtime_interview(session_id)


web_directory = Path(__file__).resolve().parents[2] / "web"
app.mount("/web", StaticFiles(directory=web_directory, html=True), name="web")
