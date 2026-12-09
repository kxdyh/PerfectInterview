import asyncio
import base64
import json
import unittest
from itertools import count
from unittest.mock import AsyncMock, patch

from app.schemas.interview import RealtimeProvider
from app.services.interview.audio_meter import SAMPLES_PER_SECOND
from app.services.interview.dashscope_realtime_adapter import DashScopeRealtimeAdapter, RealtimeSessionConfig, SessionRuntime


class IntroductionAudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []
        self.segment_lengths = []
        self.buffered_bytes = 0
        self.adapter = DashScopeRealtimeAdapter("test-key", "ws://localhost", self.events.append)
        config = RealtimeSessionConfig("room", RealtimeProvider.DASHSCOPE, "qwen-audio-test", "voice", "", ["audio", "text"])
        self.runtime = SessionRuntime(config, AsyncMock(send=self.send), response_purpose="introduction")
        self.runtime.response_idle.set()
        self.adapter.sessions["room"] = self.runtime
        self.transcripts = (f"片段 {index}" for index in count(1))
        pcm = b"\xff\x03" * SAMPLES_PER_SECOND
        self.audio = {"type": "audio.chunk", "sessionId": "room", "payloadBase64": base64.b64encode(pcm).decode("ascii")}

    async def send(self, message):
        event = json.loads(message)
        if event["type"] == "input_audio_buffer.append":
            self.buffered_bytes += len(base64.b64decode(event["audio"]))
        elif event["type"] == "input_audio_buffer.clear":
            self.buffered_bytes = 0
        elif event["type"] == "input_audio_buffer.commit":
            self.segment_lengths.append(self.buffered_bytes / (2 * SAMPLES_PER_SECOND))
            self.buffered_bytes = 0
            transcript = next(self.transcripts)
            if transcript is None:
                result = {"type": "conversation.item.input_audio_transcription.failed", "error": {"message": "转写失败"}}
            else:
                result = {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": f"item-{len(self.segment_lengths)}",
                    "transcript": transcript,
                }
            self.adapter._handle_provider_event(self.runtime, result)

    async def record(self, seconds):
        for _ in range(seconds):
            await self.adapter.handle_client_event(self.audio)

    async def submit(self):
        await self.adapter.handle_client_event({"type": "answer.commit", "sessionId": "room"})

    async def test_two_minutes_are_merged_only_after_submit(self):
        await self.record(120)
        self.assertEqual(self.segment_lengths, [28, 28, 28, 28])
        self.assertFalse(any(event["type"] in {"answer.committed", "transcript.final"} for event in self.events))

        await self.submit()

        self.assertEqual(self.segment_lengths, [28, 28, 28, 28, 8])
        commits = [event for event in self.events if event["type"] == "answer.committed"]
        finals = [event["text"] for event in self.events if event["type"] == "transcript.final"]
        self.assertEqual([event["audioMetrics"]["duration_seconds"] for event in commits], [120])
        self.assertEqual(finals, ["片段 1\n片段 2\n片段 3\n片段 4\n片段 5"])

    async def test_two_minute_technical_answer_uses_the_same_transcription_segments(self):
        self.runtime.response_purpose = "question"
        await self.record(120)

        await self.submit()

        self.assertEqual(self.segment_lengths, [28, 28, 28, 28, 8])
        commits = [event for event in self.events if event["type"] == "answer.committed"]
        finals = [event["text"] for event in self.events if event["type"] == "transcript.final"]
        self.assertEqual([event["audioMetrics"]["duration_seconds"] for event in commits], [120])
        self.assertEqual(finals, ["片段 1\n片段 2\n片段 3\n片段 4\n片段 5"])

    async def test_submit_at_segment_boundary_uses_transcript_without_empty_commit(self):
        await self.record(28)
        await self.submit()

        self.assertEqual(self.segment_lengths, [28])
        self.assertEqual([event["text"] for event in self.events if event["type"] == "transcript.final"], ["片段 1"])

    async def test_failed_segment_requires_a_new_introduction(self):
        self.transcripts = iter([None, "剩余片段", "重新介绍"])
        await self.record(29)
        await self.submit()
        finals = [event for event in self.events if event["type"] == "transcript.final"]
        self.assertEqual([(event["text"], event.get("failed")) for event in finals], [("", True)])

        await self.record(1)
        await self.submit()
        finals = [event for event in self.events if event["type"] == "transcript.final"]
        self.assertEqual(finals[-1]["text"], "重新介绍")

    async def test_skip_discards_buffer_and_waits_for_pending_segment(self):
        with patch.object(self.adapter, "_handle_provider_event") as provider_event:
            await self.record(29)
            deferred_transcript = provider_event.call_args.args[1]

        skipping = asyncio.create_task(self.adapter.skip_introduction("room"))
        await asyncio.sleep(0)
        self.assertFalse(skipping.done())
        self.assertEqual(self.buffered_bytes, 0)
        self.adapter._handle_provider_event(self.runtime, deferred_transcript)
        self.assertTrue(await asyncio.wait_for(skipping, timeout=1))

        self.runtime.response_purpose = "question"
        await self.record(1)
        await self.submit()
        self.assertEqual(self.segment_lengths, [28, 1])
        commits = [event["audioMetrics"]["duration_seconds"] for event in self.events if event["type"] == "answer.committed"]
        finals = [event["text"] for event in self.events if event["type"] == "transcript.final"]
        self.assertEqual(commits, [1])
        self.assertEqual(finals, ["片段 2"])
