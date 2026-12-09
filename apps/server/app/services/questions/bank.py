import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from typing import Literal
from unicodedata import normalize

from app.schemas.interview import CommunityQuestionSource, InterviewSessionSnapshot, ResumeProject, TechnicalQuestion
from app.services.questions.question_text import clean_question_stem
from app.services.questions.source_types import Candidate, SourceKind, community_candidate
from app.services.questions.topics import DOMAIN_NAMES, TOPICS, contains_keyword, role_domain, topics_in

Difficulty = Literal["basic", "applied", "advanced"]
QuestionCategory = Literal["interview", "technical"]
DIFFICULTY_RANK = {"basic": 0, "applied": 1, "advanced": 2}
SENIORITY_TARGET = {"intern": 0, "junior": 0, "middle": 1, "senior": 2}

AGENT_FRAMEWORK_CAPABILITIES = {
    "LangGraph": ("编排", "工作流", "状态机", "状态流转", "检查点", "多智能体", "workflow", "state machine"),
    "LangChain": ("工具调用", "函数调用", "工具路由", "tool calling", "tool use", "function calling"),
}


@dataclass(frozen=True)
class SourceArticle:
    url: str
    title: str
    platform: str
    kind: SourceKind | None = None
    published_on: str | None = None
    license: str | None = None


@dataclass(frozen=True)
class CommunityQuestion:
    text: str
    topic: str
    domain: str
    difficulty: Difficulty


@dataclass(frozen=True)
class QuestionMatch:
    text: str
    source: CommunityQuestionSource
    project: ResumeProject

    def matches_spoken(self, question: str) -> bool:
        written = compact(self.text)
        spoken = compact(question)
        return bool(spoken) and (
            written in spoken or SequenceMatcher(None, written, spoken, autojunk=False).ratio() >= 0.63
        )


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    url TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    read_at TEXT NOT NULL,
    filter_key TEXT NOT NULL DEFAULT '',
    kind TEXT,
    published_on TEXT,
    license TEXT
);
CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    topic TEXT NOT NULL,
    domain TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    source_url TEXT NOT NULL REFERENCES sources(url),
    category TEXT NOT NULL DEFAULT 'interview'
);
CREATE INDEX IF NOT EXISTS question_topic ON questions(topic, domain);
CREATE TABLE IF NOT EXISTS collection_tags (
    tag TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_runs (
    started_at TEXT PRIMARY KEY,
    finished_at TEXT,
    scanned INTEGER NOT NULL DEFAULT 0,
    posts INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    coverage TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS collection_queue (
    filter_key TEXT NOT NULL,
    url TEXT NOT NULL,
    platform TEXT NOT NULL,
    host TEXT NOT NULL,
    priority INTEGER NOT NULL,
    candidate TEXT NOT NULL,
    handled INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT,
    PRIMARY KEY (filter_key, url)
);
CREATE INDEX IF NOT EXISTS pending_collection ON collection_queue(filter_key, handled, retry_at);
CREATE TABLE IF NOT EXISTS collection_cooldowns (
    host TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    retry_at TEXT NOT NULL
);
"""


class QuestionBank:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            columns = {column["name"] for column in db.execute("PRAGMA table_info(sources)")}
            for column, definition in (
                ("filter_key", "TEXT NOT NULL DEFAULT ''"), ("kind", "TEXT"), ("published_on", "TEXT"), ("license", "TEXT"),
            ):
                if column not in columns:
                    db.execute(f"ALTER TABLE sources ADD COLUMN {column} {definition}")
            if "category" not in {column["name"] for column in db.execute("PRAGMA table_info(questions)")}:
                db.execute("ALTER TABLE questions ADD COLUMN category TEXT NOT NULL DEFAULT 'interview'")
            db.execute("CREATE INDEX IF NOT EXISTS question_category_topic ON questions(category, topic)")
            db.execute("CREATE INDEX IF NOT EXISTS question_source_category ON questions(source_url, category)")
            self._clean_legacy_technical_questions(db)
            if "coverage" not in {column["name"] for column in db.execute("PRAGMA table_info(sync_runs)")}:
                db.execute("ALTER TABLE sync_runs ADD COLUMN coverage TEXT NOT NULL DEFAULT '[]'")
            db.executemany(
                "INSERT OR IGNORE INTO automation_settings (key, value) VALUES (?, ?)",
                (("enabled", "1"), ("daily_time", "08:30")),
            )

    @staticmethod
    def _clean_legacy_technical_questions(db: sqlite3.Connection) -> None:
        rows = db.execute("SELECT id, text, topic FROM questions WHERE category='technical'").fetchall()
        for row in rows:
            text = clean_question_stem(row["text"])
            if text == row["text"]:
                continue
            if len(text) < 6 or not text.endswith(("？", "?")):
                db.execute("DELETE FROM questions WHERE id=?", (row["id"],))
                continue
            key = "technical:" + normalize("NFKC", row["topic"]).casefold() + ":" + compact(text)
            question_id = sha256(key.encode("utf-8")).hexdigest()[:24]
            duplicate = db.execute("SELECT id FROM questions WHERE id=?", (question_id,)).fetchone()
            if duplicate and duplicate["id"] != row["id"]:
                db.execute("DELETE FROM questions WHERE id=?", (row["id"],))
            else:
                db.execute("UPDATE questions SET id=?, text=? WHERE id=?", (question_id, text, row["id"]))

    def get_tags(self) -> list[str]:
        with closing(self._connect()) as db:
            return [row["tag"] for row in db.execute("SELECT tag FROM collection_tags ORDER BY tag COLLATE NOCASE")]

    def add_tag(self, tag: str) -> list[str]:
        value = " ".join(tag.split())[:48]
        if not value:
            raise ValueError("标签不能为空。")
        with closing(self._connect()) as db, db:
            duplicate = db.execute(
                "SELECT tag FROM collection_tags WHERE lower(tag)=lower(?) LIMIT 1", (value,)
            ).fetchone()
            if duplicate is None:
                db.execute("INSERT INTO collection_tags (tag, created_at) VALUES (?, ?)", (value, now()))
        return self.get_tags()

    def remove_tag(self, tag: str) -> list[str]:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM collection_tags WHERE lower(tag)=lower(?)", (tag.strip(),))
        return self.get_tags()

    def automation_settings(self) -> dict[str, object]:
        with closing(self._connect()) as db:
            rows = {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM automation_settings")}
        return {"enabled": rows.get("enabled", "1") == "1", "dailyTime": rows.get("daily_time", "08:30")}

    def set_automation_settings(self, *, enabled: bool | None = None, daily_time: str | None = None) -> dict[str, object]:
        if daily_time is not None and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", daily_time):
            raise ValueError("每日时间必须是 HH:MM。")
        with closing(self._connect()) as db, db:
            if enabled is not None:
                db.execute("INSERT OR REPLACE INTO automation_settings (key, value) VALUES ('enabled', ?)", ("1" if enabled else "0",))
            if daily_time is not None:
                db.execute("INSERT OR REPLACE INTO automation_settings (key, value) VALUES ('daily_time', ?)", (daily_time,))
        return self.automation_settings()

    def enqueue(self, filter_key: str, candidates: list[Candidate]) -> None:
        with closing(self._connect()) as db, db:
            db.executemany(
                """INSERT INTO collection_queue (filter_key, url, platform, host, priority, candidate)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(filter_key, url) DO UPDATE SET
                priority=excluded.priority, candidate=excluded.candidate
                WHERE excluded.priority <= collection_queue.priority""",
                ((filter_key, entry.url, entry.platform, entry.host, entry.priority, json.dumps(asdict(entry), ensure_ascii=False))
                 for entry in candidates),
            )

    def pending(self, filter_key: str, blocked: set[str], limit: int) -> list[Candidate]:
        placeholders = ",".join("?" for _ in blocked)
        host_filter = f"AND host NOT IN ({placeholders})" if blocked else ""
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""SELECT candidate FROM (
                    SELECT candidate, priority, ROW_NUMBER() OVER (PARTITION BY platform ORDER BY priority, rowid) AS position
                    FROM collection_queue WHERE filter_key=? AND handled=0 AND (retry_at IS NULL OR retry_at<=?) {host_filter}
                ) ORDER BY position, priority LIMIT ?""",
                (filter_key, now(), *blocked, limit),
            )
            candidates = [json.loads(row["candidate"]) for row in rows]
            for entry in candidates:
                entry.pop("fetch_url", None)
            return [Candidate(**entry) for entry in candidates]

    def mark_collected(self, filter_key: str, url: str, retry: bool = False, *,
                       retry_at: datetime | None = None) -> None:
        if retry and retry_at is None:
            retry_at = datetime.now(timezone.utc) + timedelta(hours=20)
        retry_stamp = retry_at.astimezone(timezone.utc).isoformat() if retry and retry_at else None
        with closing(self._connect()) as db, db:
            db.execute("UPDATE collection_queue SET handled=?, retry_at=? WHERE filter_key=? AND url=? AND handled=0",
                       (not retry, retry_stamp, filter_key, url))

    def active_source_cooldowns(self) -> dict[str, tuple[str, datetime]]:
        with closing(self._connect()) as db:
            return {
                row["host"]: (row["reason"], datetime.fromisoformat(row["retry_at"]))
                for row in db.execute("SELECT host, reason, retry_at FROM collection_cooldowns WHERE retry_at>?", (now(),))
            }

    def pause_source(self, host: str, reason: str, retry_at: datetime) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO collection_cooldowns (host, reason, retry_at) VALUES (?, ?, ?)
                ON CONFLICT(host) DO UPDATE SET reason=excluded.reason, retry_at=excluded.retry_at
                WHERE excluded.retry_at > collection_cooldowns.retry_at""",
                (host, reason, retry_at.astimezone(timezone.utc).isoformat()),
            )

    def recheck(self, filter_key: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE collection_queue SET handled=0, retry_at=NULL WHERE filter_key=?", (filter_key,))

    def pending_counts(self, filter_key: str) -> dict[str, int]:
        with closing(self._connect()) as db:
            return dict(db.execute(
                "SELECT platform, COUNT(*) FROM collection_queue WHERE filter_key=? AND handled=0 GROUP BY platform", (filter_key,)
            ).fetchall())

    def imported_interview_candidates(self) -> list[Candidate]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT s.url, s.title, s.published_on FROM sources s
                WHERE s.status='imported' AND s.kind IN ('interview', 'archive')
                AND EXISTS (SELECT 1 FROM questions q WHERE q.source_url=s.url AND q.category='interview')
                ORDER BY s.published_on DESC, s.url""",
            ).fetchall()
        return [candidate for row in rows if (candidate := community_candidate(
            row["url"], title=row["title"], published_on=row["published_on"] or "", priority=16,
        ))]

    def save(
        self, source: SourceArticle, status: str, questions: list[CommunityQuestion], filter_key: str = "",
        *, category: QuestionCategory | None = None,
    ) -> int:
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO sources (url, platform, title, status, read_at, filter_key, kind, published_on, license)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET title=excluded.title, read_at=excluded.read_at,
                filter_key=excluded.filter_key, kind=COALESCE(excluded.kind, sources.kind),
                published_on=COALESCE(excluded.published_on, sources.published_on),
                license=COALESCE(excluded.license, sources.license),
                status=CASE WHEN sources.status='imported' THEN sources.status ELSE excluded.status END""",
                (source.url, source.platform, source.title, status, now(), filter_key, source.kind, source.published_on, source.license),
            )
            category = category or ("technical" if source.kind == "technical" else "interview")
            count = 0
            for question in questions:
                text = clean_question_stem(question.text) if category == "technical" else question.text
                if category == "technical" and (len(text) < 6 or not text.endswith(("？", "?"))):
                    continue
                key = compact(text)
                if category == "technical":
                    key = "technical:" + normalize("NFKC", question.topic).casefold() + ":" + key
                id_value = sha256(key.encode("utf-8")).hexdigest()[:24]
                count += db.execute(
                    "INSERT OR IGNORE INTO questions (id, text, topic, domain, difficulty, source_url, category) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (id_value, text, question.topic, question.domain, question.difficulty, source.url, category),
                ).rowcount
            db.execute("UPDATE collection_queue SET handled=1, retry_at=NULL WHERE filter_key=? AND url=?",
                       (filter_key, source.url))
            return count

    def start_run(self) -> str:
        stamp = now()
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO sync_runs (started_at) VALUES (?)", (stamp,))
        return stamp

    def update_run(self, stamp: str, scanned: int, posts: int, inserted: int, coverage: list[dict],
                   *, finished: bool = False, error: str | None = None) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE sync_runs SET finished_at=?, scanned=?, posts=?, inserted=?, error=?, coverage=? WHERE started_at=?",
                (now() if finished else None, scanned, posts, inserted, error, json.dumps(coverage, ensure_ascii=False), stamp),
            )

    def stats(self) -> dict:
        with closing(self._connect()) as db:
            total = db.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            counts = dict(db.execute("SELECT category, COUNT(*) FROM questions GROUP BY category").fetchall())
            posts = db.execute("SELECT COUNT(DISTINCT source_url) FROM questions").fetchone()[0]
            scanned = db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            platforms = [dict(row) for row in db.execute(
                "SELECT s.platform AS name, COUNT(q.id) AS questions "
                "FROM questions q JOIN sources s ON s.url=q.source_url GROUP BY s.platform ORDER BY questions DESC"
            )]
            domains = [
                {"name": DOMAIN_NAMES.get(row["domain"], row["domain"]), "questions": row["total"]}
                for row in db.execute("SELECT domain, COUNT(*) AS total FROM questions GROUP BY domain ORDER BY total DESC")
            ]
            recent = db.execute(
                "SELECT started_at AS startedAt, finished_at AS finishedAt, scanned, posts, inserted, error, coverage "
                "FROM sync_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            last = recent if recent and recent["finishedAt"] else db.execute(
                "SELECT started_at AS startedAt, finished_at AS finishedAt, scanned, posts, inserted, error, coverage "
                "FROM sync_runs WHERE finished_at IS NOT NULL ORDER BY started_at DESC LIMIT 1"
            ).fetchone()

        def run_info(row: sqlite3.Row | None) -> dict | None:
            if row is None:
                return None
            result = dict(row)
            result["sources"] = json.loads(result.pop("coverage"))
            return result

        return {"questions": total, "questionCounts": {key: counts.get(key, 0) for key in ("interview", "technical")},
                "posts": posts, "scanned": scanned, "platforms": platforms, "domains": domains,
                "tags": self.get_tags(), "automation": self.automation_settings(),
                "lastSync": run_info(last), "syncProgress": run_info(recent) if recent and not recent["finishedAt"] else None}

    def browse(self, *, keyword: str, domain: str | None, difficulty: Difficulty | None,
               page: int, page_size: int, category: QuestionCategory | None = None) -> dict:
        filters = []
        params = []
        if category:
            filters.append("q.category = ?")
            params.append(category)
        if domain:
            filters.append("q.domain = ?")
            params.append(domain)
        if difficulty:
            filters.append("q.difficulty = ?")
            params.append(difficulty)
        for term in dict.fromkeys(keyword.lower().split()):
            filters.append("instr(lower(q.text || ' ' || q.topic || ' ' || s.title || ' ' || s.platform), ?) > 0")
            params.append(term)

        match = " FROM questions q JOIN sources s ON s.url = q.source_url"
        if filters:
            match += " WHERE " + " AND ".join(filters)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*)" + match, params).fetchone()[0]
            last_page = max(1, (total + page_size - 1) // page_size)
            page = min(page, last_page)
            rows = db.execute(
                "SELECT q.id, q.text, q.topic, q.domain, q.difficulty, q.category, "
                "s.url, s.title, s.platform, s.kind, s.published_on, s.license" + match
                + " ORDER BY q.rowid DESC LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()

        items = [
            {
                "id": row["id"], "text": row["text"], "topic": row["topic"], "domain": row["domain"],
                "domainName": DOMAIN_NAMES.get(row["domain"], row["domain"]), "difficulty": row["difficulty"], "category": row["category"],
                "source": {"title": row["title"], "platform": row["platform"], "url": row["url"],
                           "kind": row["kind"], "publishedOn": row["published_on"], "license": row["license"]},
            }
            for row in rows
        ]
        return {"items": items, "total": total, "page": page, "pageSize": page_size}

    def technical_candidates(
        self, session: InterviewSessionSnapshot, topics: list[str],
    ) -> dict[str, list[TechnicalQuestion]]:
        if not topics:
            return {}
        placeholders = ",".join("?" for _ in topics)
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT q.*, s.url, s.title, s.platform FROM questions q JOIN sources s ON s.url=q.source_url "
                f"WHERE q.category='technical' AND q.topic IN ({placeholders})", topics,
            ).fetchall()
        target = SENIORITY_TARGET.get(session.job_profile.seniority if session.job_profile else "", 1)
        ranked = sorted(rows, key=lambda row: (
            abs(DIFFICULTY_RANK[row["difficulty"]] - target),
            sha256((session.session_id + row["id"]).encode()).hexdigest(),
        ))
        candidates: dict[str, list[TechnicalQuestion]] = defaultdict(list)
        for row in ranked:
            topic = row["topic"]
            candidates[topic].append(TechnicalQuestion(
                topic=topic, text=row["text"], source=CommunityQuestionSource(
                    question_id=row["id"], title=row["title"], url=row["url"], platform=row["platform"],
                    topic=topic, difficulty=row["difficulty"],
                ),
            ))
        return dict(candidates)

    def select_project_questions(self, session: InterviewSessionSnapshot, answer: str) -> list[QuestionMatch]:
        resume = session.resume_profile
        if resume is None:
            return []
        projects = [project for project in resume.projects if any(detail.strip() for detail in project.highlights)]
        if not projects:
            return []

        current = session.current_turn
        recent = normalize("NFKC", answer + "\n" + (current.question if current else "")).casefold()
        recent_topics = {topic.label for topic in topics_in(recent)}
        job = session.job_profile
        role = role_domain(job.title) if job else None
        previous = [turn.community_source for turn in session.project_turns if turn.community_source]
        used_ids = {source.question_id for source in previous}
        used_topics = {source.topic for source in previous}
        spoken = {compact(turn.question) for turn in session.turns}
        target = SENIORITY_TARGET.get(job.seniority if job else "", 1)

        project_matches: dict[str, list[tuple[int, ResumeProject, int]]] = defaultdict(list)
        with closing(self._connect()) as db:
            known_topics = {topic.label for topic in TOPICS}
            custom_topics = {
                row["topic"] for row in db.execute("SELECT DISTINCT topic FROM questions WHERE category='interview'")
            } - known_topics
            for index, project in enumerate(projects):
                project_name = normalize("NFKC", project.name).casefold().strip()
                active_project = bool(project_name and contains_keyword(recent, project_name))
                detail_length = sum(len(compact(detail)) for detail in project.highlights)
                project_bonus = min(detail_length // 25, 6) + (10 if active_project else 0)
                for label, weight in _project_topic_weights(project, custom_topics).items():
                    project_matches[label].append((index, project, weight + project_bonus))
            if not project_matches:
                return []

            placeholders = ",".join("?" for _ in project_matches)
            rows = list(db.execute(
                "SELECT q.*, s.url, s.title, s.platform FROM questions q JOIN sources s ON s.url=q.source_url WHERE "
                f"q.category='interview' AND q.topic IN ({placeholders})", tuple(project_matches),
            ))

        best_by_topic: dict[tuple[int, str], tuple[tuple[int, str], QuestionMatch]] = {}
        for row in rows:
            if row["id"] in used_ids or compact(row["text"]) in spoken:
                continue
            topic = row["topic"]
            score = 6 if topic in recent_topics else 0
            score += 4 if role == row["domain"] else 0
            score -= 3 * abs(DIFFICULTY_RANK.get(row["difficulty"], 1) - target)
            score -= 9 if topic in used_topics else 0
            order = sha256((session.session_id + row["id"]).encode()).hexdigest()
            source = CommunityQuestionSource(
                question_id=row["id"], title=row["title"], url=row["url"], platform=row["platform"],
                topic=topic, difficulty=row["difficulty"],
            )
            for index, project, weight in project_matches[topic]:
                key = (index, topic)
                rank = (score + weight, order)
                if key not in best_by_topic or rank > best_by_topic[key][0]:
                    best_by_topic[key] = rank, QuestionMatch(row["text"], source, project)

        ranked = sorted(best_by_topic.values(), key=lambda item: item[0], reverse=True)
        return [match for _, match in ranked[:6]]


def _project_topic_weights(project: ResumeProject, custom_topics: set[str]) -> dict[str, int]:
    name = normalize("NFKC", project.name).casefold()
    details = normalize("NFKC", " ".join(project.highlights)).casefold()
    weights = {topic.label: 12 for topic in topics_in(name)}
    weights.update({topic.label: 24 for topic in topics_in(details)})

    if weights.keys() & {"Agent 工具调用", "LangGraph", "LangChain", "LangChain4j"}:
        for framework, capabilities in AGENT_FRAMEWORK_CAPABILITIES.items():
            if any(contains_keyword(details, capability) for capability in capabilities):
                weights.setdefault(framework, 18)

    for label in custom_topics:
        keyword = normalize("NFKC", label).casefold().strip()
        if not keyword:
            continue
        if contains_keyword(details, keyword):
            weights[label] = 24
        elif contains_keyword(name, keyword):
            weights[label] = 12
    return weights


def compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", normalize("NFKC", text).casefold())


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
