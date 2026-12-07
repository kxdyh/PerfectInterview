export interface SessionReport {
  reportId: string;
  sessionId: string;
  overallScore: number | null;
  scoreBreakdown: Record<string, number>;
  answeredCount: number;
  assessedCount: number;
  strengths: string[];
  weaknesses: string[];
  followUpSuggestions: string[];
  improvedAnswerExample: string;
  nextTrainingPlan: string[];
}
