import asyncio
import json
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from itertools import count, islice
from urllib.parse import quote, urlencode, urljoin
from xml.etree import ElementTree

from lxml import html
from lxml.etree import ParserError

from app.services.questions.collector import CommunitySources, INTERVIEW_TITLE, SPAM_TITLE, SourceError
from app.services.questions.source_types import (
    CNBLOGS, COMMUNITIES, CSDN, DEV, GITHUB_PLATFORM, GITHUB_RAW, JUEJIN, LANGCHAIN_FORUM, NOWCODER, SEGMENTFAULT,
    Candidate, community_candidate, publication_date,
)
from app.services.questions.topics import collection_topics, topic_by_tag

ARCHIVES = (
    "通用知识/最新AI-Agent面经索引.md",
    "通用知识/2026-10-Agent面经来源与答案资料.md",
    "字节跳动/真实面经-牛客实录.md",
    "华为/真实面经-网络实录.md",
    "小红书/真实面经-牛客实录.md",
)
ARCHIVE_REPO = "Zchary1106/agent-interview-hub"
LINK = re.compile(r"https?://[^\s)\]<>”’，]+")
FORUM_CATEGORIES = (("LangGraph", "langgraph/13"), ("LangChain", "langchain/14"))


@dataclass
class SourceCoverage:
    name: str
    entry: str
    indexes: int = 0
    discovered: int = 0
    read: int = 0
    matched: int = 0
    inserted: int = 0
    failed: int = 0
    pending: int = 0
    note: str = ""
    fallback_read: int = 0
    cooldown_until: str | None = None


class Discovery:
    def __init__(self, sources: CommunitySources, tags: tuple[str, ...], since: date,
                 enqueue: Callable[[list[Candidate]], None]) -> None:
        self.sources = sources
        self.tags = tags
        self.since = since
        self.enqueue = enqueue
        entries = {
            NOWCODER: "公开站点地图和推荐分页",
            JUEJIN: "公开订阅和面经索引链接",
            SEGMENTFAULT: "按标签搜索公开结果",
            CNBLOGS: "AI 和 Python 分类分页",
            CSDN: "AI、Python 和后端公开频道",
            DEV: "按标签查询公开文章",
            LANGCHAIN_FORUM: "LangGraph 和 LangChain 分类分页",
        }
        self.coverage = {name: SourceCoverage(name, entries[host]) for host, (name, _) in COMMUNITIES.items()}
        self.coverage[GITHUB_PLATFORM] = SourceCoverage(GITHUB_PLATFORM, "公开面经索引，回访社区原帖")
        self.discovered: dict[str, set[str]] = defaultdict(set)

    def report(self, host: str) -> SourceCoverage:
        return self.coverage[GITHUB_PLATFORM if host == GITHUB_RAW else COMMUNITIES[host][0]]

    async def run(self, include_archive: bool, discussion_only: bool) -> None:
        terms = self.tags or ("后端", "前端", "大模型", "算法", "数据工程", "测试")
        searches = tuple(dict.fromkeys((topic.label if (topic := topic_by_tag(term)) else term) for term in terms))
        jobs = [
            self.nowcoder(discussion_only), self.nowcoder_recommendations(discussion_only), self.juejin(),
            *(self.segmentfault(term) for term in searches),
            self.cnblogs("ai"), self.cnblogs("python"),
            *(self.csdn(category) for category in ("ai", "python", "backend")),
            *(self.dev(tag) for tag in self.dev_tags(terms)),
            *(self.langchain_forum(label, category) for label, category in FORUM_CATEGORIES
              if not self.tags or collection_topics(label, "", self.tags)),
        ]
        if include_archive:
            jobs.append(self.archives(discussion_only))
        await asyncio.gather(*jobs)

    async def index(self, host: str, path: str, size: int = 700_000) -> str:
        report = self.report(host)
        try:
            result = await self.sources.download(f"https://{host}{path}", size)
        except SourceError as exc:
            report.note = str(exc)
            if exc.retry_at:
                report.cooldown_until = exc.retry_at.isoformat()
            return ""
        report.indexes += 1
        return result

    def push(self, candidates: list[Candidate]) -> None:
        if not candidates:
            return
        for candidate in candidates:
            unique = self.discovered[candidate.platform]
            if candidate.url not in unique:
                unique.add(candidate.url)
                self.coverage[candidate.platform].discovered += 1
        self.enqueue(candidates)

    def recent(self, value: str) -> bool:
        published = publication_date(value)
        return published is None or published >= self.since

    def topical(self, title: str, text: str = "") -> bool:
        return not SPAM_TITLE.search(title) and bool(collection_topics(title, text, self.tags))

    @staticmethod
    def dev_tags(terms: tuple[str, ...]) -> tuple[str, ...]:
        slugs = {"ai coding": "ai", "大模型": "ai", "ai应用开发": "ai", "后端": "backend", "前端": "webdev"}
        tags = {slugs.get(term.casefold(), term.casefold()) for term in terms}
        return tuple(sorted(tag for tag in tags if re.fullmatch(r"[a-z][a-z0-9]{1,31}", tag)))

    async def nowcoder(self, discussion_only: bool) -> None:
        sitemap = ["/sitemap.xml"]
        visited = set()
        while sitemap:
            path = sitemap.pop(0)
            if path in visited:
                continue
            visited.add(path)
            raw = await self.index(NOWCODER, path, 18_000_000)
            if path == "/sitemap.xml" and NOWCODER in self.sources.robots:
                sitemap.extend(f"/sitemap/{area}/sitemap.xml" for area in ("nowpick", "circle", "subject"))
            if not raw:
                continue
            try:
                root = ElementTree.fromstring(raw)
            except ElementTree.ParseError:
                self.report(NOWCODER).note = "部分公开站点地图未返回完整索引。"
                continue
            pages = []
            for entry in root:
                link = (entry.findtext("{*}loc") or "").strip()
                nested = re.fullmatch(r"https://www\.nowcoder\.com(/(?:[\w-]+/)*sitemap[\w-]*\.xml)", link)
                if nested:
                    sitemap.append(nested.group(1))
                else:
                    candidate = community_candidate(link, priority=70)
                    if (candidate and (not discussion_only or "/discuss/" in candidate.url)
                        and self.recent(entry.findtext("{*}lastmod") or "")):
                        pages.append(candidate)
            self.push(pages)

    async def nowcoder_recommendations(self, discussion_only: bool, *, page_limit: int | None = None) -> None:
        base = f"https://{NOWCODER}"
        seen = set()
        for page in islice(count(1), page_limit):
            path = f"/?type=recommend&page={page}"
            doc = self.html_index(await self.index(NOWCODER, path), NOWCODER)
            if doc is None:
                break
            links = {}
            for anchor in doc.xpath("//a[starts-with(@href,'/discuss/') or starts-with(@href,'/feed/main/detail/')]"):
                candidate = community_candidate(urljoin(base, anchor.get("href")), priority=24)
                text = " ".join(anchor.text_content().split())
                if candidate and text and (not discussion_only or "/discuss/" in candidate.url):
                    links.setdefault(candidate, []).append(text)
            urls = {candidate.url for candidate in links}
            if not urls - seen:
                break
            self.push([
                replace(candidate, title=snippets[0]) for candidate, snippets in links.items()
                if candidate.url not in seen and (INTERVIEW_TITLE.search(snippets[0]) or self.topical(snippets[0], " ".join(snippets)))
            ])
            seen.update(urls)
            if not doc.xpath("//a[contains(@href,$next)]", next=f"type=recommend&page={page + 1}"):
                break

    async def archives(self, discussion_only: bool) -> None:
        for path in ARCHIVES:
            raw = await self.index(GITHUB_RAW, "/" + ARCHIVE_REPO + "/HEAD/" + quote(path, safe="/"))
            pages = []
            for line in raw.splitlines():
                published = re.match(r"\s*\|\s*(20\d{2}-\d{2}-\d{2})\s*\|", line)
                day = published[1] if published else ""
                if not self.recent(day):
                    continue
                priority = 10 if self.topical(line) else 22
                for link in LINK.findall(line):
                    candidate = community_candidate(link.rstrip(".，。；"), published_on=day, priority=priority)
                    if candidate and not (discussion_only and "/feed/main/detail/" in candidate.url):
                        pages.append(candidate)
            self.push(pages)
        self.report(GITHUB_RAW).note = "题目归到回访成功的原帖站点。"

    async def juejin(self) -> None:
        raw = await self.index(JUEJIN, "/rss")
        if not raw:
            return
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            self.report(JUEJIN).note = "公开订阅未返回可读索引。"
            return
        pages = []
        for entry in root.findall(".//{*}item"):
            day = entry.findtext("{*}pubDate") or ""
            title, body = (entry.findtext(f"{{*}}{key}") or "" for key in ("title", "description"))
            if self.recent(day) and (self.topical(title, body) or INTERVIEW_TITLE.search(title)):
                candidate = community_candidate(entry.findtext("{*}link") or "", title=title,
                                                published_on=day, discussion=True)
                if candidate:
                    pages.append(candidate)
        self.push(pages)

    async def segmentfault(self, term: str, *, page_limit: int | None = None, interview_questions: bool = False) -> None:
        base = f"https://{SEGMENTFAULT}"
        seen = set()
        queries = (f"{term} 面试题", f"{term} 八股") if interview_questions else (f"{term} 面试", term)
        for query in queries:
            for page in islice(count(1), page_limit):
                parameters = {"q": query, **({"page": str(page)} if page > 1 else {})}
                raw = await self.index(SEGMENTFAULT, "/search?" + urlencode(parameters))
                doc = self.html_index(raw, SEGMENTFAULT)
                if doc is None:
                    break
                links = set()
                pages = []
                for anchor in doc.xpath("//a[@href]"):
                    title = " ".join(anchor.text_content().split())
                    candidate = community_candidate(urljoin(base, anchor.get("href")), title=title, discussion=True,
                                                    priority=12 if INTERVIEW_TITLE.search(title) else 32)
                    if not candidate or candidate.host != SEGMENTFAULT or not title:
                        continue
                    links.add(candidate.url)
                    if candidate.url not in seen and self.topical(title):
                        pages.append(candidate)
                if not links - seen:
                    break
                self.push(pages)
                seen.update(links)

    async def cnblogs(self, category: str, *, page_limit: int | None = None) -> None:
        base = f"https://{CNBLOGS}"
        seen = set()
        for page in islice(count(1), page_limit):
            path = f"/cate/{category}/" + (str(page) if page > 1 else "")
            doc = self.html_index(await self.index(CNBLOGS, path), CNBLOGS)
            if doc is None:
                break
            next_page = f"/cate/{category}/{page + 1}"
            cards = doc.xpath("//article[contains(concat(' ',normalize-space(@class),' '),' post-item ')]")
            pages = []
            recent_cards = 0
            for card in cards:
                anchors = card.xpath(".//a[contains(@class, 'post-item-title') and @href]")
                if not anchors:
                    continue
                anchor = anchors[0]
                published = card.xpath(".//*[contains(@class,'post-meta-item')]/span/text()")
                day = next((value.strip() for value in published if publication_date(value)), "")
                if not self.recent(day):
                    continue
                recent_cards += 1
                title = " ".join(anchor.text_content().split())
                candidate = community_candidate(urljoin(base, anchor.get("href")), title=title, published_on=day,
                                                discussion=True, priority=40)
                if candidate and candidate.host == CNBLOGS and candidate.url not in seen and self.topical(title, card.text_content()):
                    seen.add(candidate.url)
                    pages.append(candidate)
            self.push(pages)
            if not recent_cards or not doc.xpath("//a[@href=$next]", next=next_page):
                break

    async def csdn(self, category: str) -> None:
        doc = self.html_index(await self.index(CSDN, "/nav/" + category), CSDN)
        if doc is None:
            return
        pages = []
        for card in doc.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' article-item ')]"):
            anchors = card.xpath(".//a[contains(@href, '/article/details/')]")
            if not anchors:
                continue
            title = " ".join(anchors[0].text_content().split())
            if not self.topical(title, card.text_content()) and not INTERVIEW_TITLE.search(title):
                continue
            candidate = community_candidate(anchors[0].get("href"), title=title, discussion=True, priority=35)
            if candidate and candidate.host == CSDN:
                pages.append(candidate)
        self.push(pages)

    def html_index(self, raw: str, host: str):
        if not raw:
            return None
        try:
            return html.fromstring(raw.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
        except (ParserError, ValueError):
            self.report(host).note = "公开列表未返回可读页面。"
            return None

    async def dev(self, tag: str, *, page_limit: int | None = None, top_days: int = 365) -> None:
        seen = set()
        for page in islice(count(1), page_limit):
            path = "/api/articles?" + urlencode({"tag": tag, "page": page, "top": top_days, "per_page": 50})
            articles = self.json_index(await self.index(DEV, path), DEV)
            if not isinstance(articles, list) or not articles:
                break
            new_ids = {item["id"] for item in articles if isinstance(item, dict) and "id" in item} - seen
            if not new_ids:
                break
            seen.update(new_ids)
            pages = []
            for item in articles:
                if not isinstance(item, dict) or item.get("id") not in new_ids:
                    continue
                title = str(item.get("title") or "")
                day = str(item.get("published_at") or "")
                scope = " ".join(str(value) for value in item.get("tag_list", []) if isinstance(value, str))
                text = scope + " " + str(item.get("description") or "")
                if not self.recent(day) or not self.topical(title, text):
                    continue
                candidate = community_candidate(str(item.get("url") or ""), title=title, published_on=day, scope=scope,
                                                discussion=True, priority=25 if self.topical(title) else 38)
                if candidate and candidate.host == DEV:
                    pages.append(candidate)
            self.push(pages)

    async def langchain_forum(self, label: str, category: str) -> None:
        seen = set()
        for page in count(0):
            path = f"/c/oss-product-help-lc-and-lg/{category}.json?order=created&page={page}"
            result = self.json_index(await self.index(LANGCHAIN_FORUM, path), LANGCHAIN_FORUM)
            topic_list = result.get("topic_list", {}) if isinstance(result, dict) else {}
            items = topic_list.get("topics", [])
            new_ids = {item["id"] for item in items if isinstance(item, dict) and "id" in item} - seen
            if not new_ids:
                break
            seen.update(new_ids)
            pages = []
            for item in items:
                if not isinstance(item, dict) or item.get("id") not in new_ids:
                    continue
                day = str(item.get("created_at") or "")
                if not self.recent(day):
                    continue
                title = str(item.get("title") or "")
                url = f"https://{LANGCHAIN_FORUM}/t/{item.get('slug')}/{item['id']}"
                candidate = community_candidate(url, title=title, published_on=day, scope=label,
                                                discussion=True, priority=22 if self.topical(title) else 31)
                if candidate:
                    pages.append(candidate)
            self.push(pages)
            if not pages or not topic_list.get("more_topics_url"):
                break

    def json_index(self, raw: str, host: str):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            self.report(host).note = "公开接口未返回可读索引。"
            return None
