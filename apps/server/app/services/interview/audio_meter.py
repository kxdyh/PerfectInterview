from array import array
from math import sqrt

from app.schemas.interview import AnswerAudioMetrics

SAMPLES_PER_SECOND = 16_000
FRAME_BYTES = 640
VOICE_LEVEL = 520
PAUSE_FRAMES = 30


class AudioMeter:
    def __init__(self) -> None:
        self.pending = bytearray()
        self.total_bytes = 0
        self.voiced_frames = 0
        self.quiet_frames = 0
        self.pauses = 0

    def add(self, pcm: bytes) -> None:
        self.total_bytes += len(pcm)
        self.pending.extend(pcm)
        usable = len(self.pending) // FRAME_BYTES * FRAME_BYTES
        for offset in range(0, usable, FRAME_BYTES):
            samples = array("h", self.pending[offset:offset + FRAME_BYTES])
            level = sqrt(sum(sample * sample for sample in samples) / len(samples))
            if level >= VOICE_LEVEL:
                if self.voiced_frames and self.quiet_frames >= PAUSE_FRAMES:
                    self.pauses += 1
                self.voiced_frames += 1
                self.quiet_frames = 0
            else:
                self.quiet_frames += 1
        del self.pending[:usable]

    def metrics(self) -> AnswerAudioMetrics:
        return AnswerAudioMetrics(
            duration_seconds=round(self.total_bytes / (SAMPLES_PER_SECOND * 2), 2),
            voiced_seconds=round(self.voiced_frames * FRAME_BYTES / (SAMPLES_PER_SECOND * 2), 2),
            pause_count=self.pauses,
        )
