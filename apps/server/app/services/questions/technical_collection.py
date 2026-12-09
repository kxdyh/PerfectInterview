import asyncio
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from urllib.parse import quote

from app.services.questions.bank import CommunityQuestion, Difficulty, QuestionBank, SourceArticle, compact
from app.services.questions.collector import (
    INTERVIEW_ARCHIVE, INTERVIEW_TITLE, SPAM_TITLE, CommunitySources, Page, SourceError, clean_text,
)
from app.services.questions.curation import curate
from app.services.questions.discovery import Discovery, SourceCoverage
from app.services.questions.question_text import clean_question_stem
from app.services.questions.source_types import CNBLOGS, GITHUB_RAW, LANGCHAIN_FORUM, NOWCODER, Candidate
from app.services.questions.technologies import known_technologies
from app.services.questions.topics import DOMAIN_NAMES, collection_topics, role_domain, topic_by_tag, topics_in
from app.services.qwen.dashscope_client import DashScopeClient, ModelError


@dataclass(frozen=True)
class TechnicalDocument:
    repository: str
    branch: str
    path: str
    title: str
    topic: str
    domain: str
    license: str
    difficulty: Difficulty = "basic"
    sections: tuple[tuple[str, str], ...] = ()
    required_terms: str = ""

    @property
    def raw_url(self) -> str:
        return f"https://{GITHUB_RAW}/{self.repository}/{self.branch}/{quote(self.path)}"

    @property
    def source(self) -> SourceArticle:
        url = f"https://github.com/{self.repository}/blob/{self.branch}/{quote(self.path)}"
        return SourceArticle(url, self.title, self.repository, kind="technical", license=self.license)


JAVAGUIDE = "Snailclimb/JavaGuide"
FRONTEND_HANDBOOK = "yangshun/front-end-interview-handbook"
HANDBOOK_ZH = "website/i18n/zh-CN/docusaurus-plugin-content-docs/current"
LANGCHAIN_DOCS = "langchain-ai/docs"
TECHNICAL_DOCUMENTS = (
    TechnicalDocument(JAVAGUIDE, "main", "docs/java/concurrent/java-concurrent-questions-01.md",
                      "Java 并发常见面试题", "Java", "backend", "Apache-2.0"),
    TechnicalDocument(JAVAGUIDE, "main", "docs/java/concurrent/java-concurrent-questions-02.md",
                      "Java 并发进阶常见面试题", "Java", "backend", "Apache-2.0", "advanced"),
    TechnicalDocument(JAVAGUIDE, "main", "docs/java/jvm/jvm-garbage-collection.md",
                      "JVM 垃圾回收", "JVM", "backend", "Apache-2.0", "applied", (
                          ("可达性分析算法", "JVM 的可达性分析如何判断对象能否被回收？"),
                          ("引用计数法", "为什么引用计数无法单独处理 JVM 中的循环引用？"),
                          ("垃圾收集算法", "JVM 的标记清除和标记整理主要有什么区别？"),
                      )),
    TechnicalDocument(JAVAGUIDE, "main", "docs/system-design/framework/spring/spring-knowledge-and-questions-summary.md",
                      "Spring 常见面试题", "Spring", "backend", "Apache-2.0"),
    TechnicalDocument(JAVAGUIDE, "main", "docs/database/mysql/mysql-questions-01.md",
                      "MySQL 基础与应用常见面试题", "MySQL", "backend", "Apache-2.0"),
    TechnicalDocument(JAVAGUIDE, "main", "docs/database/redis/redis-questions-01.md",
                      "Redis 常见面试题", "Redis", "backend", "Apache-2.0"),
    TechnicalDocument(JAVAGUIDE, "main", "docs/database/redis/redis-questions-02.md",
                      "Redis 进阶常见面试题", "Redis", "backend", "Apache-2.0", "advanced"),
    TechnicalDocument(FRONTEND_HANDBOOK, "main", f"{HANDBOOK_ZH}/javascript-questions.md",
                      "JavaScript 面试题", "JavaScript", "frontend", "MIT"),
    TechnicalDocument(FRONTEND_HANDBOOK, "main", f"{HANDBOOK_ZH}/css-questions.md",
                      "CSS 面试题", "CSS", "frontend", "MIT"),
    TechnicalDocument("golang/website", "master", "_content/doc/faq.md",
                      "Go 官方常见问题", "Go", "backend", "BSD-3-Clause", "applied",
                      required_terms=r"goroutine|channel|concurren|garbage collect|pointer|interface|map\b|slice|generic|nil\b"),
    TechnicalDocument("python/cpython", "main", "Doc/faq/design.rst",
                      "Python 官方设计常见问题", "Python", "backend", "PSF-2.0", "applied",
                      required_terms=r"string|method|exception|list|dict|tuple|mutable|memory|thread|interpreter|function|scope|class|compil"),
    TechnicalDocument(LANGCHAIN_DOCS, "main", "src/oss/langgraph/graph-api.mdx",
                      "LangGraph Graph API", "LangGraph", "ai", "MIT", "applied", (
                          ("StateGraph", "LangGraph 的 StateGraph 如何在节点之间传递状态？"),
                          ("Reducers", "LangGraph 的 reducer 如何决定节点输出怎样合并进状态？"),
                          ("Super-steps", "LangGraph 如何用 super-step 划分可并行运行的节点？"),
                      )),
    TechnicalDocument(LANGCHAIN_DOCS, "main", "src/oss/langgraph/persistence.mdx",
                      "LangGraph 持久化机制", "LangGraph", "ai", "MIT", "applied", (
                          ("Checkpointer vs. store", "LangGraph 的 checkpointer 和 store 分别负责什么？"),
                          ("Checkpoints growing unboundedly", "为什么 LangGraph 的检查点数量可能持续增长？"),
                      )),
    TechnicalDocument(LANGCHAIN_DOCS, "main", "src/oss/langchain/tools.mdx",
                      "LangChain 工具定义", "LangChain", "ai", "MIT", "applied", (
                          ("Basic tool definition", "LangChain 怎么从工具函数生成供模型使用的参数定义？"),
                          ("Access context", "LangChain 的工具如何访问一次调用的运行时上下文？"),
                          ("Custom tool description", "LangChain 的工具描述为什么会影响模型选择工具？"),
                      )),
    TechnicalDocument(LANGCHAIN_DOCS, "main", "src/oss/langchain/agents.mdx",
                      "Agent 的模型与工具", "Agent", "ai", "MIT", "applied", (
                          ("Tools", "Agent 的工具调用里，模型如何拿到工具执行的结果？"),
                          ("Agent state", "Agent 为什么要在多轮模型与工具调用间保留状态？"),
                          ("Structured output", "Agent 的结构化输出和普通文本输出在下游处理时有什么区别？"),
                      )),
    TechnicalDocument("microsoft/generative-ai-for-beginners", "main", "15-rag-and-vector-databases/README.md",
                      "RAG 与向量数据库", "RAG", "ai", "MIT", "applied", (
                          ("From text to embeddings", "RAG 为什么要将文档片段转成嵌入向量再检索？"),
                          ("Re-ranking", "RAG 在初步检索后为什么还需要重排序？"),
                          ("Evaluation Metrics", "如何分别评估 RAG 的检索结果与最终答案？"),
                      )),
)

_MARKDOWN_HEADING = re.compile(r"^ {0,3}#{2,5}\s+(.+?)\s*#*$")
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")
_QUESTION_CUE = re.compile(
    r"什么是|为何|为什么|怎么|如何|有哪些|有何|用来做什么|有什么|区别|优缺点|原理|机制|"
    r"^请?(?:解释|阐述|描述|简述|简要说明|简要描述|说一[下说])"
)
_NEEDS_CONTEXT = re.compile(
    r"(?:下面|下列|以下|上述|上面).{0,30}(?:代码|例子|示例|表达式|语句|选项)|下图|输出结果|"
    r"(?:你的|你们的).{0,10}(?:项目|系统)|你(?:是否|曾经)遇到|"
    r"\b(?:the following (?:code|example)|the code above|the output of)\b", re.I,
)
_TECHNICAL_SOURCE = re.compile(r"八股|高频题|技术问答|\b(?:faq|technical questions)\b", re.I)
_STEM_PREFIX = re.compile(
    r"^(?:(?:第\s*)?[（(]?\d{1,3}(?:[.．]\d{1,3})*(?:\s*题|[、.．)）:：]|\s+|(?=[\u3400-\u9fff]))"
    r"|(?:Q(?:uestion)?|问|问题)\s*\d{0,3}\s*[:：]"
    r"|(?:[一二三四五初复终]\s*面|技术面|基础层|进阶层)\s*[:：])\s*", re.I,
)
_STEM_CUE = re.compile(
    r"什么(?:是|叫|区别|作用|情况|用|原理|关系|条件)|为什么|为何|如何|怎样|怎么|哪些|有何|"
    r"^(?:请)?(?:简述|解释|说说|谈谈|对比|描述)|"
    r"^(?:what|why|how|when|where|which|can|does|do|explain|compare|describe|define)\b",
    re.I,
)
_STEM_FRAGMENT = re.compile(r"(?:原理|机制|区别|作用|优缺点|实现方式|执行流程|应用场景)$")
_NON_TECHNICAL = re.compile(
    r"^(?:答案|解答|参考|答[:：]|answer\b|solution\b|那|比如|关于它|有没有|有无|了解过|用过|遇到过)|"
    r"(?:自我介绍|到岗|薪资|面试建议|职业规划|接到\s*offer|候选人|你|我们|我当时|自己的|自己做|平时|"
    r"这个|这些|这几个|这种|这一种|上述|上面|下面|下图|它的?|有没有(?:做|使用|尝试|遇到|了解)|"
    r"面试官(?:问|追问)|面试(?:会问|考什么|最怕)|反问|真高频|原题|前面提到|"
    r"小伙伴|被问到|接下来.{0,8}解答|资料包含|点击.{0,15}(?:获取|领取)|"
    r"推荐.{0,12}(?:资源|资料|课程)|加群|扫码)|"
    r"\b(?:your|you use|have you|in the (?:previous|above) question|is this a good interview)\b",
    re.I,
)
_CONCEPT_TECHNOLOGY = {
    "Redis 持久化": "Redis",
    "缓存穿透与击穿": "Redis",
    "数据库事务隔离": "SQL",
    "数据库索引": "SQL",
    "Java 线程池": "Java",
    "JavaScript 事件循环": "JavaScript",
    "RAG 检索": "RAG",
    "Transformer 注意力": "Transformer",
    "大模型训练": "LLM",
    "LLM 推理": "LLM",
    "大模型评测": "LLM",
    "大语言模型": "LLM",
    "Agent 工具调用": "Agent",
    "TCP 与网络": "TCP",
}
_TECHNOLOGY_DOMAINS = {
    **dict.fromkeys(("LangChain4j", "MCP", "Dify", "AutoGen", "CrewAI", "PyTorch", "LLM", "Transformer"), "ai"),
    **dict.fromkeys(("Go", "JVM", "Django", "Flask", "Rust", "C#", ".NET", "SQLite", "MongoDB",
                     "Kafka", "RabbitMQ", "RocketMQ", "Redis", "PostgreSQL", "MySQL"), "backend"),
    **dict.fromkeys(("Node.js", "TypeScript", "CSS"), "frontend"),
    **dict.fromkeys(("Docker", "Kubernetes", "Git", "Linux", "HTTP", "TCP"), "infra"),
    **dict.fromkeys(("Flink", "Spark", "SQL"), "data"),
}
_DATABASE_TECHNOLOGIES = {"MySQL", "PostgreSQL", "SQLite", "MongoDB", "Redis", "SQL"}


def document_headings(raw: str, rst: bool) -> Iterator[str]:
    fence = ""
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        if marker := _FENCE.match(line):
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = ""
            continue
        if fence:
            continue
        if match := _MARKDOWN_HEADING.match(line):
            yield match[1]
        elif rst and line.endswith("?") and index + 1 < len(lines) and re.fullmatch(r"[-=]{8,}", lines[index + 1]):
            yield line


def extract_technical_questions(document: TechnicalDocument, raw: str) -> list[CommunityQuestion]:
    questions = []
    seen = set()
    adapted_sections = {compact(heading): question for heading, question in document.sections}
    for heading in document_headings(raw, rst=document.path.endswith(".rst")):
        heading = re.sub(r"\s*\{#[^}]+\}\s*$", "", heading)
        heading = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", heading)
        heading = " ".join(heading.replace("\x60", "").split()).lstrip("⭐️★☆0123456789.、 )")
        if adapted_sections:
            question = adapted_sections.get(compact(heading))
            if not question:
                continue
        else:
            if document.required_terms and not re.search(document.required_terms, heading, re.I):
                continue
            if not heading.endswith(("？", "?")) and not _QUESTION_CUE.search(heading):
                continue
            if not 9 <= len(heading) <= 145 or _NEEDS_CONTEXT.search(heading) or len(re.findall(r"[？?]", heading)) > 1:
                continue
            question = heading.rstrip("。.!！?？") + "？"
        key = compact(question)
        if key not in seen:
            seen.add(key)
            questions.append(CommunityQuestion(question, document.topic, document.domain, document.difficulty))
    return questions


def extract_community_questions(page: Page, tags: tuple[str, ...]) -> list[CommunityQuestion]:
    title = page.source.title
    if SPAM_TITLE.search(title) or not (
        INTERVIEW_TITLE.search(title) or _TECHNICAL_SOURCE.search(title) or INTERVIEW_TITLE.search(page.excerpt[:400])
    ):
        return []
    tag_technologies = set(known_technologies("\n".join(tags)))
    tag_names = {tag.casefold() for tag in tags}
    if "数据库" in tag_names:
        tag_technologies.update(_DATABASE_TECHNOLOGIES)
    questions = []
    seen = set()
    for line in [title, *page.excerpt.splitlines()]:
        line = clean_text(line).lstrip("#>+-* \x60")
        for part in re.split(r"(?<=[？?])", line):
            original_stem = _STEM_PREFIX.sub("", part.strip(" \x60“”\"'。；;")).strip()
            stem = clean_question_stem(original_stem)
            if not 6 <= len(stem) <= 145 or _NEEDS_CONTEXT.search(stem) or _NON_TECHNICAL.search(stem):
                continue
            is_question = stem.endswith(("？", "?")) or _STEM_CUE.search(stem)
            if not is_question and not _STEM_FRAGMENT.search(stem):
                continue
            explicit_topics = known_technologies(stem) or known_technologies(original_stem)
            concepts = topics_in(stem) or topics_in(original_stem)
            names = explicit_topics or list(dict.fromkeys(
                _CONCEPT_TECHNOLOGY[concept.label] for concept in concepts if concept.label in _CONCEPT_TECHNOLOGY
            ))
            for topic in names:
                domain = _TECHNOLOGY_DOMAINS.get(topic) or next(
                    (concept.domain for concept in topics_in(topic)), role_domain(topic) or "general",
                )
                if tags and not (
                    topic in tag_technologies or tag_names.intersection((domain, DOMAIN_NAMES[domain].casefold()))
                    or collection_topics(topic, stem, tags)
                ):
                    continue
                question = stem.rstrip("。!！?？")
                if not known_technologies(stem):
                    question_topic = explicit_topics[0] if explicit_topics else topic
                    question_topic = "大模型" if question_topic == "LLM" else question_topic
                    question = f"{question_topic} 中，{question}"
                question += "？" if is_question else "是什么？"
                key = compact(question)
                if key not in seen:
                    seen.add(key)
                    difficulty: Difficulty = "applied" if re.search(r"优化|选型|调优|权衡|trade.off|tuning", question, re.I) else "basic"
                    questions.append(CommunityQuestion(question, topic, domain, difficulty))
                break
    return questions


class TechnicalDiscovery(Discovery):
    async def discover(self) -> None:
        terms = self.tags or ("大模型", "后端", "前端", "数据库", "计算机网络")
        terms = tuple(dict.fromkeys("大模型" if term.casefold() == "ai" else term for term in terms))
        page_limit = 2 if len(terms) <= 6 else 1
        await asyncio.gather(
            self.archives(False),
            self.nowcoder_recommendations(False, page_limit=2),
            self.juejin(),
            *(self.segmentfault(term, page_limit=page_limit, interview_questions=True) for term in terms),
            *(self.cnblogs(category, page_limit=2) for category in ("ai", "python")),
            *(self.csdn(category) for category in ("ai", "python", "backend")),
            *(self.dev(tag, page_limit=2, top_days=1460) for tag in ("interview", "interviewquestions")),
        )

    def push(self, candidates: list[Candidate]) -> None:
        interview_pages = []
        for candidate in candidates:
            title = candidate.title
            if candidate.host == LANGCHAIN_FORUM or SPAM_TITLE.search(title):
                continue
            is_question_list = INTERVIEW_ARCHIVE.search(title) or _TECHNICAL_SOURCE.search(title)
            if is_question_list:
                candidate = replace(candidate, priority=min(10, candidate.priority))
            if not title or is_question_list or INTERVIEW_TITLE.search(title):
                interview_pages.append(candidate)
        super().push(interview_pages)


async def collect_technical_communities(
    sources: CommunitySources, bank: QuestionBank, tags: tuple[str, ...], *, ai: DashScopeClient | None = None,
    limit: int, recheck: bool, on_progress: Callable[[list[SourceCoverage]], None],
) -> list[SourceCoverage]:
    key_material = "technical-community-v1\n" + "\n".join(tag.casefold() for tag in tags)
    filter_key = sha256(key_material.encode()).hexdigest()[:16]
    if recheck:
        bank.recheck(filter_key)
    available = asyncio.Event()

    def enqueue(pages: list[Candidate]) -> None:
        bank.enqueue(filter_key, pages)
        available.set()

    discovery = TechnicalDiscovery(sources, tags, date.min, enqueue)
    discovery.report(CNBLOGS).entry = "公开分类和已收录面经"
    discovery.report(NOWCODER).entry = "公开推荐、面经索引和已收录面经"
    discovery.push(bank.imported_interview_candidates())

    def reports() -> list[SourceCoverage]:
        pending = bank.pending_counts(filter_key)
        for entry in discovery.coverage.values():
            entry.pending = pending.get(entry.name, 0)
        return [entry for entry in discovery.coverage.values() if entry.indexes or entry.discovered or entry.note or entry.pending]

    model_slots = asyncio.Semaphore(3)

    async def collect(candidate: Candidate) -> None:
        report = discovery.coverage[candidate.platform]
        try:
            page = await sources.read_technical(candidate)
        except SourceError as exc:
            report.failed += 1
            report.note = report.note or str(exc)
            if exc.retry_at:
                report.cooldown_until = exc.retry_at.isoformat()
            bank.mark_collected(filter_key, candidate.url, retry=exc.retry, retry_at=exc.retry_at)
            return
        report.read += 1
        report.fallback_read += int(page.fallback_read)
        questions = extract_community_questions(page, tags)
        question_topics = tuple(dict.fromkeys(
            topic for question in questions if (topic := topic_by_tag(question.topic)) is not None
        ))
        has_rewrite_model = ai is not None and ai.api_key.strip() not in ("", "your_dashscope_api_key_here")
        if questions and question_topics and not has_rewrite_model:
            report.failed += 1
            report.note = report.note or "配置百炼 API Key 后才能改写社区题，来源已安排重试。"
            bank.mark_collected(filter_key, candidate.url, retry=True)
            on_progress(reports())
            return
        if has_rewrite_model and questions and question_topics:
            material = "\n".join(question.text for question in questions[:20])
            curated_page = Page(page.source, material, page.scope, page.fallback_read)
            try:
                async with model_slots:
                    questions = await curate(ai, curated_page, question_topics)
            except ModelError:
                report.failed += 1
                report.note = report.note or "技术题改写失败，已安排下次处理。"
                bank.mark_collected(filter_key, candidate.url, retry=True)
                on_progress(reports())
                return
        report.matched += bool(questions)
        report.inserted += bank.save(
            page.source, "imported" if questions else "filtered", questions, filter_key, category="technical",
        )

    on_progress(reports())
    discovery_task = asyncio.create_task(discovery.discover())
    discovery_task.add_done_callback(lambda _: available.set())
    try:
        attempted = 0
        while attempted < limit:
            available.clear()
            batch = bank.pending(filter_key, set(sources.stopped), min(12, limit - attempted))
            if batch:
                await asyncio.gather(*(collect(candidate) for candidate in batch))
                attempted += len(batch)
                on_progress(reports())
            elif discovery_task.done():
                break
            else:
                await available.wait()
        await discovery_task
    finally:
        if not discovery_task.done():
            discovery_task.cancel()
            await asyncio.gather(discovery_task, return_exceptions=True)
    return reports()


async def collect_technical_documents(
    sources: CommunitySources, bank: QuestionBank, tags: tuple[str, ...],
) -> list[SourceCoverage]:
    terms = {tag.casefold().strip() for tag in tags}
    topics = set(known_technologies("\n".join(tags)))
    coverage: dict[str, SourceCoverage] = {}
    for doc in TECHNICAL_DOCUMENTS:
        if terms and doc.topic not in topics and not terms.intersection(
            (doc.topic.casefold(), doc.domain, DOMAIN_NAMES[doc.domain].casefold(), "八股", "技术八股"),
        ):
            continue
        report = coverage.setdefault(doc.repository, SourceCoverage(doc.repository, "公开八股题集或技术文档"))
        report.discovered += 1
        try:
            raw = await sources.download(doc.raw_url, 800_000)
        except SourceError as exc:
            report.failed += 1
            report.pending += int(exc.retry)
            report.note = report.note or str(exc)
            if exc.retry_at:
                report.cooldown_until = exc.retry_at.isoformat()
            continue
        report.read += 1
        questions = extract_technical_questions(doc, raw)
        report.matched += bool(questions)
        report.inserted += bank.save(doc.source, "imported" if questions else "filtered", questions)
    return list(coverage.values())
