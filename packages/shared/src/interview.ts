export type SessionStatus =
  | "created"
  | "ready"
  | "in_progress"
  | "paused"
  | "finished";

export type Role = "system" | "assistant" | "candidate";

export type RealtimeProvider = "dashscope" | "server-orchestrated";

export type RoomPhase =
  | "idle"
  | "connecting"
  | "listening"
  | "transcribing"
  | "thinking"
  | "speaking"
  | "finished";

export interface ResumeProfile {
  resumeId: string;
  summary: string;
  strengths: string[];
  technicalStack?: string[] | null;
  projects: Array<{
    name: string;
    highlights: string[];
  }>;
}

export interface JobProfile {
  jobId: string;
  title: string;
  seniority: "intern" | "junior" | "middle" | "senior";
  keywords: string[];
  focusAreas: string[];
  technicalStack?: string[] | null;
}

export interface TranscriptSegment {
  id: string;
  sessionId: string;
  turnId: string;
  role: Role;
  text: string;
  isFinal: boolean;
  createdAt: string;
}

export interface ScoreCard {
  completeness: number;
  star: number;
  jobMatch: number;
  clarity: number;
  speech?: number | null;
  technicalAccuracy?: number | null;
  evidence?: Array<{ dimension: string; quote: string; comment: string }>;
  rubricVersion?: string;
  summary: string;
  improvementTips: string[];
}

export interface AnswerAudioMetrics {
  duration_seconds: number;
  voiced_seconds: number;
  pause_count: number;
  characters_per_minute?: number | null;
}

export interface CommunityQuestionSource {
  questionId: string;
  title: string;
  url: string;
  platform: string;
  topic: string;
  difficulty: "basic" | "applied" | "advanced";
}

export type ConversationIntent = "greeting" | "audio_check" | "think" | "repeat" | "clarify" | "unclear" | "probe";
export type QuestionStage = "technical" | "project";

export interface InterviewExchange {
  intent: ConversationIntent;
  candidate: string;
  interviewer?: string | null;
}

export interface InterviewTurn {
  turnId: string;
  turnIndex: number;
  question: string;
  stage?: QuestionStage;
  answer?: string;
  followUpReason?: string;
  focus?: string | null;
  communitySource?: CommunityQuestionSource | null;
  exchanges?: InterviewExchange[];
  scoreCard?: ScoreCard;
}

export interface InterviewSessionSnapshot {
  sessionId: string;
  status: SessionStatus;
  realtimeProvider?: RealtimeProvider;
  resumeProfile?: ResumeProfile;
  jobProfile?: JobProfile;
  currentTurn?: InterviewTurn;
  turns: InterviewTurn[];
  introduction?: { prompt: string; answer?: string | null; skipped?: boolean } | null;
}

export type ClientRealtimeEvent =
  | {
      type: "session.start";
      sessionId: string;
      provider?: RealtimeProvider;
      instructions?: string;
      voice?: string;
      outputModalities?: Array<"audio" | "text">;
    }
  | {
      type: "audio.chunk";
      sessionId: string;
      chunkId: string;
      mimeType: string;
      payloadBase64: string;
      sampleRate?: 16000 | 24000;
    }
  | {
      type: "answer.commit";
      sessionId: string;
      turnId: string;
    }
  | {
      type: "introduction.skip";
      sessionId: string;
    }
  | {
      type: "assistant.interrupt";
      sessionId: string;
      reason: "candidate_barge_in" | "speech_detected" | "manual_stop";
    }
  | {
      type: "realtime.session.configure";
      sessionId: string;
      provider: "dashscope";
      model: string;
      voice: string;
      instructions: string;
      outputModalities: Array<"audio" | "text">;
    }
  | {
      type: "realtime.response.create";
      sessionId: string;
      response: {
        modalities: Array<"audio" | "text">;
        prompt?: string;
      };
    };

export type ServerRealtimeEvent =
  | {
      type: "session.connected";
      sessionId: string;
      provider: RealtimeProvider;
      model: string;
      supportsImages: boolean;
      phase: RoomPhase;
      introductionPending: boolean;
      introductionAnswer?: string;
      introductionSkipped?: boolean;
      stage: "introduction" | QuestionStage;
    }
  | {
      type: "transcript.partial";
      sessionId: string;
      turnId: string;
      text: string;
    }
  | {
      type: "transcript.final";
      sessionId: string;
      turnId?: string;
      text: string;
      intent?: ConversationIntent | null;
      stage?: "introduction";
      failed?: boolean;
    }
  | {
      type: "interviewer.introduction";
      sessionId: string;
      text: string;
    }
  | {
      type: "introduction.skipped";
      sessionId: string;
    }
  | {
      type: "interviewer.replied";
      sessionId: string;
      turnId: string;
      text: string;
      intent: ConversationIntent;
    }
  | {
      type: "interviewer.question";
      sessionId: string;
      turnId: string;
      text: string;
      turnIndex: number;
      stage: QuestionStage;
      technicalSkipped?: boolean;
      activeQuestion?: string;
      focus?: string | null;
      followUpReason?: string;
      communitySource?: CommunityQuestionSource | null;
    }
  | {
      type: "score.updated";
      sessionId: string;
      turnId: string;
      scoreCard: ScoreCard;
      audioMetrics?: AnswerAudioMetrics | null;
    }
  | {
      type: "answer.committed";
      sessionId: string;
      audioMetrics: AnswerAudioMetrics;
    }
  | {
      type: "turn.evaluation.started" | "turn.evaluation.failed";
      sessionId: string;
      turnId: string;
      message?: string;
    }
  | {
      type: "turn.latency";
      sessionId: string;
      turnId: string;
      latency: {
        commitToTranscriptMs: number;
        transcriptToRequestMs: number;
        commitToFirstAudioMs: number;
      };
    }
  | {
      type: "assistant.audio.ready";
      sessionId: string;
      turnId: string;
      audioUrl: string;
    }
  | {
      type: "assistant.response.created";
      sessionId: string;
      turnId: string;
      purpose?: "introduction" | "question" | "exchange";
    }
  | {
      type: "assistant.audio.delta";
      sessionId: string;
      turnId: string;
      deltaBase64: string;
    }
  | {
      type: "assistant.transcript.delta";
      sessionId: string;
      turnId: string;
      delta: string;
    }
  | {
      type: "assistant.transcript.done";
      sessionId: string;
      turnId: string;
      text: string;
    }
  | {
      type: "room.phase.changed";
      sessionId: string;
      phase: RoomPhase;
    }
  | {
      type: "interrupt.confirmed";
      sessionId: string;
      source: "manual" | "speech_detected";
      message: string;
    }
  | {
      type: "provider.error";
      sessionId: string;
      message: string;
      retryable: boolean;
      fatal?: boolean;
    }
  | {
      type: "report.ready";
      sessionId: string;
      reportId: string;
    };
