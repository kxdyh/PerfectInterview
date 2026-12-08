import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote

from app.services.questions.bank import CommunityQuestion, Difficulty, QuestionBank, SourceArticle, compact
from app.services.questions.collector import CommunitySources, SourceError
from app.services.questions.discovery import SourceCoverage
from app.services.questions.source_types import GITHUB_RAW
from app.services.questions.technologies import known_technologies
from app.services.questions.topics import DOMAIN_NAMES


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
