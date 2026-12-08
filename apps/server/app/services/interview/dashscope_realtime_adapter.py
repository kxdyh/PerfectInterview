import asyncio
import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app.schemas.interview import RealtimeProvider, RoomPhase
from app.services.interview.audio_meter import AudioMeter, SAMPLES_PER_SECOND

ResponsePurpose = Literal["introduction", "question", "exchange"]
MIN_AUDIO_BYTES = SAMPLES_PER_SECOND * 2 // 10
# Qwen-Audio 的单段上限为 30 秒，留出余量并优先在自然停顿处切段。
INTRODUCTION_SEGMENT_BYTES = SAMPLES_PER_SECOND * 2 * 28
INTRODUCTION_PAUSE_BYTES = SAMPLES_PER_SECOND * 2 * 25


@dataclass
class RealtimeSessionConfig:
    session_id: str
    provider: RealtimeProvider
    model: str
    voice: str
    instructions: str
    output_modalities: list[str]

    @property
    def supports_images(self) -> bool:
        return not self.model.startswith("qwen-audio-")


@dataclass
class IntroductionCapture:
    buffered_bytes: int = 0
    parts: list[str] = field(default_factory=list)
    pending_segment: asyncio.Future[None] | None = None
    error: str | None = None

    def transcript(self, tail: str = "") -> str:
        return "\n".join([*self.parts, tail]).strip()


@dataclass
class SessionRuntime:
    config: RealtimeSessionConfig
    socket: ClientConnection
    listener: asyncio.Task[None] | None = None
    response_idle: asyncio.Event = field(default_factory=asyncio.Event)
    response_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    phase: RoomPhase = RoomPhase.LISTENING
    interrupted: bool = False
    audio: AudioMeter = field(default_factory=AudioMeter)
    awaiting_transcript: bool = False
    transcript_item_id: str | None = None
    response_purpose: ResponsePurpose = "question"
    introduction: IntroductionCapture | None = None


class RealtimeError(RuntimeError):
    pass


class DashScopeRealtimeAdapter:
    """把房间的 JSON 事件与百炼实时 WebSocket 协议互相转换。"""

    def __init__(
        self,
        api_key: str,
        realtime_url: str,
        emitter: Callable[[dict[str, Any]], None],
    ) -> None:
        self.api_key = api_key.strip()
        self.realtime_url = realtime_url
        self.emitter = emitter
        self.sessions: dict[str, SessionRuntime] = {}

    async def connect(self, config: RealtimeSessionConfig) -> None:
        if not self.api_key or self.api_key == "your_dashscope_api_key_here":
            raise RealtimeError("请在项目根目录的 .env 填写 DASHSCOPE_API_KEY。")

        url = httpx.URL(self.realtime_url).copy_set_param("model", config.model)
        try:
            socket = await connect(
                str(url),
                additional_headers={"Authorization": f"Bearer {self.api_key}"},
                open_timeout=12,
                close_timeout=2,
            )
        except InvalidStatus as exc:
            raise RealtimeError(f"百炼实时连接失败（HTTP {exc.response.status_code}）。") from exc
        except (OSError, asyncio.TimeoutError) as exc:
            raise RealtimeError("无法连接百炼实时语音，请检查网络或业务空间配置。") from exc

        try:
            await self._wait_for_event(socket, "session.created")
            audio_format = "pcm16" if config.supports_images else "pcm"
            await self._send(
                socket,
                "session.update",
                session={
                    "modalities": config.output_modalities,
                    "voice": config.voice,
                    "instructions": config.instructions,
                    "input_audio_format": audio_format,
                    "output_audio_format": audio_format,
                    "input_audio_transcription": (
                        {"model": "qwen3-asr-flash-realtime"} if config.supports_images else {"language": "zh"}
                    ),
                    # 浏览器负责提交回答，编排器根据转写决定下一句语音。
                    "turn_detection": None,
                },
            )
            await self._wait_for_event(socket, "session.updated")
        except BaseException:
            await socket.close()
            raise

        runtime = SessionRuntime(config=config, socket=socket)
        runtime.response_idle.set()
        self.sessions[config.session_id] = runtime
        self._emit(
            runtime,
            "session.connected",
            provider=config.provider.value,
            model=config.model,
            supportsImages=config.supports_images,
            phase=runtime.phase.value,
        )
        runtime.listener = asyncio.create_task(self._listen(runtime))

    async def _wait_for_event(self, socket: ClientConnection, event_type: str) -> None:
        async def receive() -> None:
            while True:
                event = json.loads(await socket.recv())
                if event["type"] == event_type:
                    return
                if event["type"] == "error":
                    raise RealtimeError(self._error_message(event))

        try:
            await asyncio.wait_for(receive(), timeout=12)
        except asyncio.TimeoutError as exc:
            raise RealtimeError(f"等待百炼 {event_type} 超时。") from exc

    async def _send(self, socket: ClientConnection, event_type: str, **fields: Any) -> None:
        await socket.send(json.dumps({"type": event_type, **fields}, ensure_ascii=False))

    def _emit(self, runtime: SessionRuntime, event_type: str, **fields: Any) -> None:
        self.emitter({"type": event_type, "sessionId": runtime.config.session_id, **fields})

    def _set_phase(self, runtime: SessionRuntime, phase: RoomPhase) -> None:
        if runtime.phase != phase:
            runtime.phase = phase
            self._emit(runtime, "room.phase.changed", phase=phase.value)

    def _error_message(self, event: dict[str, Any]) -> str:
        error = event.get("error") or {}
        message = str(error.get("message") or "百炼未提供错误详情。")
        return message.replace(self.api_key, "[已隐藏]")

    async def _listen(self, runtime: SessionRuntime) -> None:
        try:
            async for message in runtime.socket:
                self._handle_provider_event(runtime, json.loads(message))
        except ConnectionClosed:
            pass
        except Exception:
            self._emit(runtime, "provider.error", message="无法处理百炼实时语音事件。", retryable=True, fatal=True)
            return
        self._emit(runtime, "provider.error", message="百炼实时语音连接已断开，请重新连接。", retryable=True, fatal=True)

    def _handle_provider_event(self, runtime: SessionRuntime, event: dict[str, Any]) -> None:
        event_type = event["type"]
        if event_type == "response.created":
            if not runtime.interrupted:
                self._emit(runtime, "assistant.response.created", turnId=event.get("response", {}).get("id"),
                           purpose=runtime.response_purpose)

        elif event_type == "response.audio.delta" and not runtime.interrupted:
            self._set_phase(runtime, RoomPhase.SPEAKING)
            self._emit(
                runtime,
                "assistant.audio.delta",
                turnId=event.get("response_id"),
                deltaBase64=event.get("delta", ""),
            )

        elif event_type == "response.audio_transcript.done" and not runtime.interrupted:
            text = str(event.get("transcript") or "").strip()
            if text:
                turn_id = event.get("response_id")
                self._emit(runtime, "assistant.transcript.done", text=text, turnId=turn_id)
                if runtime.response_purpose != "introduction":
                    kind = "interviewer.replied" if runtime.response_purpose == "exchange" else "interviewer.question"
                    self._emit(runtime, kind, text=text, turnId=turn_id)

        elif event_type == "response.audio_transcript.delta" and not runtime.interrupted:
            if delta := event.get("delta"):
                self._emit(runtime, "assistant.transcript.delta", delta=delta, turnId=event.get("response_id"))

        elif event_type == "response.done":
            runtime.response_idle.set()
            if runtime.response_purpose == "exchange":
                self._emit(runtime, "assistant.exchange.done")
            elif runtime.response_purpose == "introduction" and not runtime.interrupted:
                self._emit(runtime, "interviewer.introduction")
            self._set_phase(runtime, RoomPhase.LISTENING)
            response = event.get("response") or {}
            if response.get("status") == "failed":
                detail = response.get("status_details") or {}
                self._emit(runtime, "provider.error", message=self._error_message(detail), retryable=True)

        elif event_type == "conversation.item.input_audio_transcription.delta":
            text = str(event.get("text") or "") + str(event.get("stash") or "")
            if text:
                if runtime.introduction:
                    text = runtime.introduction.transcript(text)
                self._emit(runtime, "transcript.partial", text=text, turnId=event.get("item_id"))

        elif event_type == "conversation.item.input_audio_transcription.completed":
            item_id = event.get("item_id")
            if not item_id or item_id != runtime.transcript_item_id:
                runtime.transcript_item_id = item_id
                text = str(event.get("transcript") or "").strip()
                self._receive_transcription(runtime, text, item_id)

        elif event_type == "conversation.item.input_audio_transcription.failed":
            self._receive_transcription(runtime, error=self._error_message(event))

        elif event_type == "error":
            error = event.get("error") or {}
            if error.get("param") == "response.cancel" and runtime.interrupted:
                return
            if error.get("param") == "response.create":
                runtime.response_idle.set()
                self._set_phase(runtime, RoomPhase.LISTENING)
                if runtime.response_purpose == "introduction":
                    self._emit(runtime, "interviewer.introduction")
            self._emit(runtime, "provider.error", message=self._error_message(event), retryable=True)

    def _receive_transcription(
        self, runtime: SessionRuntime, text: str = "", item_id: str | None = None, error: str | None = None,
    ) -> None:
        capture = runtime.introduction
        if capture is not None:
            capture.error = capture.error or error
            segment = capture.pending_segment
            if segment is not None and not segment.done():
                if text:
                    capture.parts.append(text)
                    self._emit(runtime, "transcript.partial", text=capture.transcript(), turnId=item_id)
                segment.set_result(None)
                return
            text = capture.transcript(text)
            error = capture.error
            runtime.introduction = None

        runtime.awaiting_transcript = False
        if error:
            self._set_phase(runtime, RoomPhase.LISTENING)
            self._emit(runtime, "transcript.final", text="", failed=True)
            self._emit(runtime, "provider.error", message=error, retryable=True)
        else:
            self._emit(runtime, "transcript.final", turnId=item_id, text=text)
            self._set_phase(runtime, RoomPhase.THINKING if text else RoomPhase.LISTENING)

    async def _wait_for_introduction_segment(self, runtime: SessionRuntime, capture: IntroductionCapture) -> bool:
        if capture.pending_segment is None:
            return True
        try:
            await asyncio.wait_for(capture.pending_segment, timeout=20)
            return True
        except asyncio.TimeoutError:
            self._emit(runtime, "provider.error", message="自我介绍转写超时，请重新连接房间后重试。", retryable=True, fatal=True)
            return False
        finally:
            capture.pending_segment = None

    async def _append_introduction_audio(self, runtime: SessionRuntime, pcm: bytes) -> None:
        capture = runtime.introduction = runtime.introduction or IntroductionCapture()
        while pcm:
            space = INTRODUCTION_SEGMENT_BYTES - capture.buffered_bytes
            chunk, pcm = pcm[:space], pcm[space:]
            await self._send(runtime.socket, "input_audio_buffer.append", audio=base64.b64encode(chunk).decode("ascii"))
            capture.buffered_bytes += len(chunk)
            runtime.audio.add(chunk)
            pause = capture.buffered_bytes >= INTRODUCTION_PAUSE_BYTES and runtime.audio.quiet_frames >= 8
            if capture.buffered_bytes == INTRODUCTION_SEGMENT_BYTES or pause:
                if not await self._wait_for_introduction_segment(runtime, capture):
                    return
                capture.pending_segment = asyncio.get_running_loop().create_future()
                capture.buffered_bytes = 0
                await self._send(runtime.socket, "input_audio_buffer.commit")

    async def _cancel_response(self, runtime: SessionRuntime) -> None:
        if not runtime.response_idle.is_set() and not runtime.interrupted:
            runtime.interrupted = True
            await self._send(runtime.socket, "response.cancel")

    async def skip_introduction(self, session_id: str) -> bool:
        runtime = self.sessions[session_id]
        await self._cancel_response(runtime)
        capture = runtime.introduction
        if capture is not None:
            if capture.buffered_bytes:
                await self._send(runtime.socket, "input_audio_buffer.clear")
            # 等待已经提交的分段完成，避免它的转写进入第一道正式题。
            if not await self._wait_for_introduction_segment(runtime, capture):
                return False
        runtime.introduction = None
        runtime.audio = AudioMeter()
        return True

    async def handle_client_event(self, event: dict[str, Any]) -> None:
        session_id = event["sessionId"]
        runtime = self.sessions[session_id]
        event_type = event.get("type")

        if event_type == "audio.chunk":
            audio = event.get("payloadBase64", "")
            try:
                pcm = base64.b64decode(audio, validate=True)
            except (binascii.Error, ValueError, TypeError) as exc:
                raise RealtimeError("录音分片格式无效。") from exc
            if len(pcm) % 2:
                raise RealtimeError("录音分片需要为 16 位 PCM。")
            if pcm:
                if runtime.response_purpose == "introduction":
                    if runtime.awaiting_transcript:
                        return
                    await self._append_introduction_audio(runtime, pcm)
                else:
                    await self._send(runtime.socket, "input_audio_buffer.append", audio=audio)
                    runtime.audio.add(pcm)
                if runtime.response_idle.is_set():
                    self._set_phase(runtime, RoomPhase.TRANSCRIBING)

        elif event_type == "answer.commit":
            if runtime.awaiting_transcript:
                raise RealtimeError("上一段回答仍在转写，请稍等片刻。")
            # 百炼提交音频要求至少 100 ms 的 16 kHz、16 bit 单声道 PCM。
            if runtime.audio.total_bytes < MIN_AUDIO_BYTES:
                if runtime.audio.total_bytes:
                    await self._send(runtime.socket, "input_audio_buffer.clear")
                runtime.audio = AudioMeter()
                runtime.introduction = None
                self._set_phase(runtime, RoomPhase.LISTENING)
                raise RealtimeError("录音太短，请重新录一遍。")
            capture = runtime.introduction
            if capture is not None and not await self._wait_for_introduction_segment(runtime, capture):
                return
            runtime.awaiting_transcript = True
            self._emit(runtime, "answer.committed", audioMetrics=runtime.audio.metrics().model_dump())
            runtime.audio = AudioMeter()
            self._set_phase(runtime, RoomPhase.THINKING)
            if capture is not None:
                if not capture.buffered_bytes:
                    self._receive_transcription(runtime)
                    return
                if capture.buffered_bytes < MIN_AUDIO_BYTES:
                    padding = base64.b64encode(bytes(MIN_AUDIO_BYTES - capture.buffered_bytes)).decode("ascii")
                    await self._send(runtime.socket, "input_audio_buffer.append", audio=padding)
            await self._send(runtime.socket, "input_audio_buffer.commit")

        elif event_type == "assistant.interrupt":
            automatic = event.get("reason") == "speech_detected"
            # 保留已上传的候选人音频。后续提交时仍可完整转写。
            await self._cancel_response(runtime)
            self._emit(
                runtime,
                "interrupt.confirmed",
                source="speech_detected" if automatic else "manual",
                message="已停止 AI 播报，可以继续回答。",
                purpose=runtime.response_purpose,
            )
            self._set_phase(runtime, RoomPhase.LISTENING)

        elif event_type == "realtime.response.create":
            response = event.get("response")
            if isinstance(response, dict):
                await self.create_response(
                    session_id=session_id,
                    prompt=str(response.get("prompt") or "").strip(),
                    modalities=response.get("modalities"),
                )

        elif event_type == "image.frame":
            if not runtime.config.supports_images:
                raise RealtimeError("当前 Qwen-Audio 实时模型支持语音和文本。")
            image = str(event.get("imageBase64") or "").strip()
            if image:
                await self._send(runtime.socket, "input_image_buffer.append", image=image)
                self._emit(runtime, "context.image.received", message="已收到图片上下文。")

    async def create_response(
        self,
        session_id: str,
        prompt: str | None = None,
        modalities: list[str] | None = None,
        purpose: ResponsePurpose = "question",
    ) -> None:
        runtime = self.sessions[session_id]
        async with runtime.response_lock:
            try:
                await asyncio.wait_for(runtime.response_idle.wait(), timeout=20)
            except asyncio.TimeoutError as exc:
                raise RealtimeError("上一段语音回复尚未结束，请重试。") from exc

            runtime.response_idle.clear()
            runtime.interrupted = False
            runtime.response_purpose = purpose
            self._set_phase(runtime, RoomPhase.THINKING)
            try:
                if prompt:
                    await self._send(
                        runtime.socket,
                        "conversation.item.create",
                        item={
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": prompt}],
                        },
                    )
                await self._send(
                    runtime.socket,
                    "response.create",
                    response={"modalities": modalities or runtime.config.output_modalities},
                )
            except Exception:
                runtime.response_idle.set()
                raise

    async def close(self, session_id: str) -> None:
        runtime = self.sessions.pop(session_id, None)
        if runtime:
            if runtime.listener is not None:
                runtime.listener.cancel()
                await asyncio.gather(runtime.listener, return_exceptions=True)
            await runtime.socket.close()
