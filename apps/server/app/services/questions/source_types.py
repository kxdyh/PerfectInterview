import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import urlsplit

NOWCODER = "www.nowcoder.com"
JUEJIN = "juejin.cn"
SEGMENTFAULT = "segmentfault.com"
CNBLOGS = "www.cnblogs.com"
CSDN = "blog.csdn.net"
DEV = "dev.to"
LANGCHAIN_FORUM = "forum.langchain.com"
GITHUB_RAW = "raw.githubusercontent.com"

SourceKind = Literal["interview", "archive", "discussion", "technical"]
COMMUNITIES = {
    NOWCODER: ("牛客网", r"/(?:discuss/\d+|feed/main/detail/[0-9a-f]{32})"),
    JUEJIN: ("掘金", r"/post/\d+"),
    SEGMENTFAULT: ("SegmentFault 思否", r"/[aq]/\d+"),
    CNBLOGS: ("博客园", r"/[^/\s]+/p/\d+(?:\.html|/[^/\s]+)?"),
    CSDN: ("CSDN", r"/[^/\s]+/article/details/\d+"),
    DEV: ("DEV Community", r"/[\w-]+/[\w-]+"),
    LANGCHAIN_FORUM: ("LangChain Forum", r"/t/[\w-]+/\d+"),
}
GITHUB_PLATFORM = "GitHub 面经整理"


@dataclass(frozen=True)
class Candidate:
    url: str
    platform: str
    title: str = ""
    published_on: str = ""
    scope: str = ""
    discussion: bool = False
    priority: int = 50

    @property
    def host(self) -> str:
        return urlsplit(self.url).netloc


def community_candidate(url: str, **details) -> Candidate | None:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    host = {"nowcoder.com": NOWCODER, "cnblogs.com": CNBLOGS, "www.juejin.cn": JUEJIN}.get(parsed.netloc, parsed.netloc)
    if parsed.scheme not in {"http", "https"} or host not in COMMUNITIES:
        return None
    platform, path_pattern = COMMUNITIES[host]
    path = parsed.path.rstrip("/")
    if not re.fullmatch(path_pattern, path):
        return None
    return replace(Candidate(f"https://{host}{path}", platform), **details)


def publication_date(value: str) -> date | None:
    value = value.strip()
    try:
        if re.match(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value[:10])
        if re.fullmatch(r"\d{10}(?:\d{3})?", value):
            return datetime.fromtimestamp(int(value[:10]), timezone.utc).date()
        return parsedate_to_datetime(value).date()
    except (ValueError, TypeError, OverflowError, OSError):
        return None
