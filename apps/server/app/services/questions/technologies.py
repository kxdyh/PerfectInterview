import re
from unicodedata import normalize

from app.schemas.interview import InterviewSessionSnapshot
from app.services.questions.topics import contains_keyword

# Match technology names separately from the broader topics used to find project questions.
TECHNOLOGY_ALIASES = {
    "LangGraph": ("lang graph", "langgraphjs", "stategraph"),
    "LangChain4j": ("langchain 4j",),
    "LangChain": ("lang chain", "langchainjs", "lcel"),
    "RAG": ("检索增强", "retrieval augmented generation", "retrieval-augmented generation"),
    "Agent": ("智能体", "工具调用", "function calling", "tool calling"),
    "MCP": ("model context protocol",),
    "LLM": ("大语言模型", "大模型"),
    "Transformer": ("self-attention", "自注意力"),
    "PyTorch": (),
    "Dify": (),
    "AutoGen": (),
    "CrewAI": (),
    "Java": (),
    "JVM": ("java 虚拟机",),
    "Spring": ("spring boot", "springboot", "spring mvc", "spring cloud"),
    "Python": (),
    "FastAPI": ("fast api",),
    "Django": (),
    "Flask": (),
    "Go": ("golang", "goroutine"),
    "C++": ("cpp",),
    "C#": ("csharp",),
    ".NET": ("dotnet", "asp.net"),
    "Rust": (),
    "JavaScript": ("js", "ecmascript"),
    "TypeScript": ("ts",),
    "Node.js": ("nodejs",),
    "React": ("reactjs", "react.js"),
    "Vue": ("vue2", "vue3", "vue.js"),
    "CSS": ("flexbox",),
    "MySQL": ("innodb",),
    "PostgreSQL": ("postgres", "pgvector"),
    "SQLite": (),
    "MongoDB": (),
    "Redis": ("瑞迪斯",),
    "Kafka": (),
    "RabbitMQ": (),
    "RocketMQ": (),
    "Flink": (),
    "Spark": (),
    "Docker": (),
    "Kubernetes": ("k8s",),
    "Linux": (),
    "Git": (),
    "HTTP": ("https", "http2", "http3", "http/2", "http/3"),
    "TCP": (),
    "SQL": (),
}
_ALIAS_LABELS = {
    alias.casefold(): name for name, aliases in TECHNOLOGY_ALIASES.items() for alias in (name, *aliases)
}
_STACK_TERM = re.compile(r"[\w .#+/-]{1,40}")


def known_technologies(raw: str) -> list[str]:
    text = normalize("NFKC", raw)
    folded = text.casefold()
    found = []
    for name, aliases in TECHNOLOGY_ALIASES.items():
        if name == "Go":
            named = bool(re.search(r"(?<![A-Za-z0-9_])Go(?![A-Za-z0-9_])", text)) or folded.strip() == "go"
        else:
            named = contains_keyword(folded, name.casefold())
        if named or any(
            (bool(re.search(r"(?<![a-z0-9_.])" + alias + r"(?![a-z0-9_])", folded))
             if alias in {"js", "ts"} else contains_keyword(folded, alias))
            for alias in aliases
        ):
            found.append(name)
    return found


def grounded_technologies(proposed: object, raw: str) -> list[str]:
    """Keep names from the original document, including stacks outside our catalogue."""

    text = normalize("NFKC", " ".join(raw.split())).casefold()
    verified = []
    if isinstance(proposed, list):
        for item in proposed[:20]:
            if not isinstance(item, str):
                continue
            term = normalize("NFKC", item.strip())
            if _STACK_TERM.fullmatch(term) and contains_keyword(text, term.casefold()):
                verified.append(_ALIAS_LABELS.get(term.casefold(), term))
    return list(dict.fromkeys([*known_technologies(raw), *verified]))[:20]


def interview_technologies(session: InterviewSessionSnapshot) -> list[str]:
    resume = session.resume_profile
    job = session.job_profile
    resume_names = []
    job_names = []
    if resume:
        resume_names = resume.technical_stack
        if resume_names is None:
            lines = [resume.summary, *resume.strengths]
            for project in resume.projects:
                lines.extend([project.name, *project.highlights])
            resume_names = known_technologies("\n".join(lines))
    if job:
        job_names = job.technical_stack
        if job_names is None:
            job_names = known_technologies("\n".join([job.title, *job.keywords, *job.focus_areas]))

    def labels(names: list[str]) -> list[str]:
        terms = (normalize("NFKC", name).strip() for name in names)
        return [_ALIAS_LABELS.get(term.casefold(), term) for term in terms if _STACK_TERM.fullmatch(term)]

    resume_labels = labels(resume_names)
    job_labels = labels(job_names)
    resume_keys = {name.casefold() for name in resume_labels}
    overlap = [name for name in job_labels if name.casefold() in resume_keys]
    ordered: dict[str, str] = {}
    for name in [*overlap, *job_labels, *resume_labels]:
        ordered.setdefault(name.casefold(), name)
    return list(ordered.values())
