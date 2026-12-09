import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.schemas.interview import InterviewSessionSnapshot


class InterviewSessionStore:
    """持久化整场面试快照，支持应用重启后继续复盘或恢复会话。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        database = sqlite3.connect(self.path, timeout=10)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA synchronous = FULL")
        return database

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as database, database:
            database.execute("PRAGMA journal_mode = WAL")
            database.execute(
                """CREATE TABLE IF NOT EXISTS interview_sessions (
                    session_id TEXT PRIMARY KEY,
                    snapshot TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            database.execute(
                "CREATE INDEX IF NOT EXISTS interview_sessions_updated ON interview_sessions(updated_at DESC)"
            )

    def load_all(self) -> list[InterviewSessionSnapshot]:
        with closing(self._connect()) as database:
            rows = database.execute(
                "SELECT snapshot FROM interview_sessions ORDER BY updated_at DESC, session_id"
            ).fetchall()
        return [InterviewSessionSnapshot.model_validate_json(row["snapshot"]) for row in rows]

    def save(self, session: InterviewSessionSnapshot) -> None:
        snapshot = session.model_dump(mode="json")
        snapshot["technical_questions"] = (
            [question.model_dump(mode="json") for question in session.technical_questions]
            if session.technical_questions is not None else None
        )
        snapshot["opening_question"] = (
            session.opening_question.model_dump(mode="json") if session.opening_question is not None else None
        )
        serialized = json.dumps(snapshot, ensure_ascii=False)
        updated_at = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as database, database:
            database.execute(
                """INSERT INTO interview_sessions (session_id, snapshot, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET snapshot=excluded.snapshot, updated_at=excluded.updated_at""",
                (session.session_id, serialized, updated_at),
            )
