import asyncio
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from lxml import html
from lxml.etree import LxmlError, ParserError
from protego import Protego
from trafilatura import extract

from app.services.questions.bank import QuestionBank, SourceArticle
from app.services.questions.source_types import (
    COMMUNITIES, CSDN, DEV, GITHUB_RAW, LANGCHAIN_FORUM, NOWCODER, Candidate, publication_date,
)
from app.services.questions.topics import collection_topics, role_domain

BOT = "PerfectInterviewQuestionBank"
ALLOWED_HOSTS = frozenset(COMMUNITIES) | {GITHUB_RAW}
MONOTONIC_RESOLUTION = time.get_clock_info("monotonic").resolution
INTERVIEW_TITLE = re.compile(r"面经|面试|技术面|[一二三四初终]面|面评|复试|试岗|\binterviews?\b", re.I)
SPAM_TITLE = re.compile(r"^(?:题解|招聘|内推)[\s|｜:：]|内推码|重生之|变成了面试官|求面经|蹲面经|有(?:没有|无)面经|好课分享|网课资源|课程分享|资料领取")
INTERVIEW_ARCHIVE = re.compile(r"面(?:经|试).{0,5}(?:整理|汇总|合集|题库)|面试题|技术八股|interview questions", re.I)
QUESTION_LINE = re.compile(r"？|\?|为什么|如何|什么是|区别|什么情况|有哪些|用过|怎么|原理|讲讲|介绍一下|设计一个")
TECHNICAL_LINE = re.compile(
    r"实战|架构|实践|问题|设计|方案|调试|优化|遇到|故障|阻塞|依赖|报错|复现|恢复|"
    r"\b(?:how|why|problem|issue|versus|vs|gotcha|trade-?off|when|debug\w*|fix\w*|block\w*|fail\w*|production|workaround)\b", re.I,
)


@dataclass(frozen=True)
class Page:
    source: SourceArticle
    excerpt: str
    scope: str = ""
    fallback_read: bool = False


class SourceError(RuntimeError):
    def __init__(self, message: str, *, retry: bool = True, retry_at: datetime | None = None) -> None:
        super().__init__(message)
        self.retry = retry
        self.retry_at = retry_at


class CommunitySources:
    def __init__(self, client: httpx.AsyncClient, bank: QuestionBank) -> None:
        self.client = client
        self.bank = bank
        self.robots: dict[str, Protego] = {}
        self.host_locks = defaultdict(asyncio.Lock)
        self.last_request: dict[str, float] = {}
        self.request_delay: dict[str, float] = {}
        self.stopped: dict[str, tuple[str, datetime | None]] = {
            host: pause for host, pause in bank.active_source_cooldowns().items() if host in ALLOWED_HOSTS
        }

    async def read(self, candidate: Candidate, tags: tuple[str, ...], since: date) -> Page:
        raw, title, text, published = await self._read_article(candidate)
        scope = title + "\n" + candidate.scope if candidate.scope else title
        recent = published is not None and since <= published <= date.today()
        excerpt = extract_excerpt(scope, text, tags, candidate.discussion, title) if recent else ""
        fallback_read = False
        if recent and not excerpt and not SPAM_TITLE.search(title):
            recovered = await self._recover_article(raw)
            if recovered:
                excerpt = extract_excerpt(scope, recovered, tags, candidate.discussion, title)
                fallback_read = bool(excerpt)
                if excerpt or not text.strip():
                    text = recovered
        if not text.strip():
            raise SourceError("公开页面没有返回可读正文或摘要。", retry=False)
        interview = bool(INTERVIEW_TITLE.search(title) or (not candidate.discussion and INTERVIEW_TITLE.search(text[:500])))
        if INTERVIEW_ARCHIVE.search(title):
            kind = "archive"
        else:
            kind = "interview" if interview else "discussion"
        source = SourceArticle(candidate.url, title, candidate.platform, kind, published.isoformat() if published else None)
        return Page(source, excerpt, scope if recent else "", fallback_read)

    async def read_technical(self, candidate: Candidate) -> Page:
        raw, title, text, published = await self._read_article(candidate)
        fallback_read = False
        if len(text.strip()) < 350 and not SPAM_TITLE.search(title):
            recovered = await self._recover_article(raw)
            if recovered and len(recovered) > len(text):
                text, fallback_read = recovered, True
        if not text.strip():
            raise SourceError("公开页面没有返回可读正文或摘要。", retry=False)
        source = SourceArticle(candidate.url, title, candidate.platform, published_on=published.isoformat() if published else None)
        return Page(source, text[:65_000], title, fallback_read)

    async def _read_article(self, candidate: Candidate) -> tuple[str, str, str, date | None]:
        raw = await self.download(candidate.url, 1_600_000, entry_point=False)
        title, text, article_date = page_content(raw, candidate.host)
        title = clean_text(title or candidate.title).replace("_牛客网", "").removesuffix(" - 掘金")[:180]
        if not title:
            raise SourceError("公开页面没有返回可读标题。", retry=False)
        return raw, title, text, article_date or publication_date(candidate.published_on)

    @staticmethod
    async def _recover_article(raw: str) -> str | None:
        try:
            return await asyncio.to_thread(extract, raw, favor_precision=True, include_comments=False)
        except (LxmlError, ValueError):
            return None

    async def download(self, url: str, size: int, *, entry_point: bool = True) -> str:
        parsed = urlsplit(url)
        host = parsed.netloc
        if parsed.scheme != "https" or host not in ALLOWED_HOSTS:
            raise SourceError("来源域名不支持。")
        async with self.host_locks[host]:
            if host in self.stopped:
                reason, retry_at = self.stopped[host]
                raise SourceError(reason, retry_at=retry_at)
            minimum_delay = 3.2 if host == DEV else 0.55
            if host not in self.robots:
                robots_url = f"https://{host}/robots.txt"
                try:
                    status, body = await self._request(host, robots_url, 100_000, minimum_delay)
                except SourceError as exc:
                    self.stopped.setdefault(host, (str(exc), exc.retry_at))
                    raise
                if status not in {200, 404}:
                    reason = f"无法读取来源访问规则（HTTP {status}）。"
                    self.stopped[host] = (reason, None)
                    raise SourceError(reason)
                if body.lstrip("\ufeff \t\r\n").startswith("<"):
                    reason = "来源访问规则返回了网页。"
                    self.stopped[host] = (reason, None)
                    raise SourceError(reason)
                self.robots[host] = Protego.parse(body.removeprefix("\ufeff"))
            robots = self.robots[host]
            if not robots.can_fetch(url, BOT):
                raise SourceError("来源访问规则不允许读取这个地址。", retry=False)
            minimum_delay = max(minimum_delay, robots.crawl_delay(BOT) or 0)
            rate = robots.request_rate(BOT)
            if rate and rate.requests > 0:
                minimum_delay = max(minimum_delay, rate.seconds / rate.requests)
            status, body = await self._request(host, url, size, minimum_delay, entry_point=entry_point)
        if status in {401, 403} or 300 <= status < 400:
            raise SourceError(f"公开入口受限或发生跳转（HTTP {status}）。", retry=False)
        if status != 200:
            raise SourceError(f"公开页面返回 HTTP {status}。", retry=status not in {404, 410, 468})
        return body

    async def _request(self, host: str, url: str, size: int, minimum_delay: float, *,
                       entry_point: bool = True) -> tuple[int, str]:
        previous_delay = max(minimum_delay, self.request_delay.get(host, 0.0))
        if host in self.last_request:
            earliest = self.last_request[host] + previous_delay
            while (remaining := earliest - time.monotonic()) > 0:
                await asyncio.sleep(max(remaining, MONOTONIC_RESOLUTION))
        started = self.last_request[host] = time.monotonic()
        success = False
        try:
            async with self.client.stream("GET", url, follow_redirects=False) as response:
                status = response.status_code
                self._check_cooldown(host, status, response.headers, entry_point=entry_point)
                if status != 200:
                    return status, ""
                data = bytearray()
                async for part in response.aiter_bytes(chunk_size=32768):
                    data.extend(part)
                    if len(data) >= size:
                        break
                body = data[:size].decode(response.encoding or "utf-8", "replace")
                success = True
                return status, body
        except (httpx.HTTPError, LookupError, ValueError) as exc:
            raise SourceError("公开页面读取失败或超时。") from exc
        finally:
            target_delay = max(minimum_delay, min(time.monotonic() - started, 20.0))
            delay = max(target_delay, (previous_delay + target_delay) / 2)
            self.request_delay[host] = delay if success else max(previous_delay, delay)

    def _check_cooldown(self, host: str, status: int, headers: httpx.Headers, *, entry_point: bool) -> None:
        if (headers.get("CF-Mitigated", "").lower() == "challenge"
                or headers.get("X-Amzn-Waf-Action", "").lower() in {"captcha", "challenge"}):
            reason, default = "来源要求访问验证，已暂停。", timedelta(hours=6)
        elif status == 403 and entry_point:
            reason, default = "来源拒绝访问（HTTP 403），已暂停。", timedelta(hours=6)
        elif status in {429, 503}:
            cause = "来源触发限流" if status == 429 else "来源暂不可用"
            reason, default = f"{cause}（HTTP {status}），已暂停。", timedelta(minutes=30)
        else:
            return
        retry_at = retry_after(headers.get("Retry-After", ""), default)
        self.bank.pause_source(host, reason, retry_at)
        self.stopped[host] = (reason, retry_at)
        raise SourceError(reason, retry_at=retry_at)


def retry_after(value: str, default: timedelta) -> datetime:
    current = datetime.now(timezone.utc)
    value = value.strip()
    if value:
        try:
            if value.isascii() and value.isdecimal():
                deadline = current + timedelta(seconds=int(value))
            else:
                deadline = parsedate_to_datetime(value)
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)
            return max(current + timedelta(seconds=1), deadline.astimezone(timezone.utc))
        except (ValueError, OverflowError):
            pass
    return current + default


def clean_text(text: str) -> str:
    text = re.sub(r"https?://[^\s\])）]+", "", text)
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.\w+\b|(?<!\d)1[3-9]\d{9}(?!\d)", "", text)
    return re.sub(r"[ \t\u00a0]+", " ", text).strip()


def page_content(raw: str, host: str) -> tuple[str, str, date | None]:
    try:
        doc = html.fromstring(raw.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
    except (ParserError, ValueError):
        return "", "", None
    headings = doc.xpath("//h1")
    heading = headings[0].text_content() if headings else ""
    metadata = doc.xpath("//meta[@property='og:title']/@content") or doc.xpath("//title/text()")
    title = heading or (metadata[0].strip() if metadata else "")
    dates = doc.xpath(
        "//meta[@property='article:published_time' or @property='bytedance:published_time' or @itemprop='datePublished']/@content"
        " | //time[@itemprop='datePublished']/@datetime | //*[@id='post-date']/text()"
    )
    dates.extend(re.findall(r'"datePublished"\s*:\s*"([^\"]+)"', raw)[:1])
    if host == NOWCODER:
        dates.extend(re.findall(r'"createTime"\s*:\s*(\d{10,13})\s*,\s*"editTime"', raw)[:1])
    if host == CSDN:
        dates.extend(doc.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' time ')]/text()")[:3])
    dates.extend(doc.xpath("//time[@datetime]/@datetime")[:1])
    published = next((value for item in dates if (value := publication_date(item))), None)
    panels = doc.xpath(
        "//*[@id='cnblogs_post_body' or @id='article_content' or @id='article-body'"
        " or contains(concat(' ',normalize-space(@class),' '),' nc-post-content ')]"
    )
    if host == LANGCHAIN_FORUM:
        panels = doc.xpath("//*[@itemprop='text' and contains(concat(' ',normalize-space(@class),' '),' post ')]")[:1]
    if not panels:
        panels = doc.xpath(
            "//article | //*[@id='article-root' or contains(concat(' ',normalize-space(@class),' '),' post-content-box ')]"
        )
    if panels:
        panel = panels[0]
        for element in panel.xpath(".//script | .//style | .//pre | .//figure | .//button | .//h1"):
            element.drop_tree()
        for element in panel.xpath(".//p | .//li | .//br | .//h2 | .//h3 | .//h4 | .//blockquote"):
            element.tail = "\n" + (element.tail or "")
        return title, panel.text_content(), published
    if host == NOWCODER:
        # Some public post pages only render the description on a direct request.
        descriptions = doc.xpath("//meta[@property='og:description' or @name='description']/@content")
        brief = descriptions[0].split("_牛客网_")[0] if descriptions else ""
        return title, brief, published
    return title, "", published


def extract_excerpt(scope: str, text: str, tags: tuple[str, ...], discussion: bool, title: str) -> str:
    interview = bool(INTERVIEW_TITLE.search(title + "\n" + text[:500]))
    if SPAM_TITLE.search(title) or not (discussion or interview):
        return ""
    raw = text[:65_000]
    # Separate flattened lists from headings, while retaining supporting context.
    raw = re.sub(r"(?<!\d)([（(]?\d{1,2}[.、）)])(?=[\u4e00-\u9fff A-Za-z])", r"\n\1", raw)
    raw = re.sub(r"([？?])(?=[^”’\" )）\n])", r"\1\n", raw)
    parts = []
    generic_domain = role_domain(title)
    title_matches = bool(collection_topics(scope, "", tags))
    for value in raw.splitlines():
        line = clean_text(re.sub(r"^\s*[\#>*+\-]+\s*", "", value))
        if not 6 <= len(line) <= 700:
            continue
        if re.search(r"^(?:参考答案|标准答案|回答思路|参考链接|关注我|点击这里|广告)[：:]", line):
            continue
        is_question = QUESTION_LINE.search(line)
        is_numbered = re.match(r"^[（(]?\d{1,2}[.、）)]\s*", line)
        relevant_line = bool(collection_topics("", line, tags))
        if (is_question or is_numbered) and (relevant_line or generic_domain or title_matches):
            parts.append(line[:440])
        elif discussion and (relevant_line or (title_matches and TECHNICAL_LINE.search(line))):
            parts.append(line[:440])
    if discussion and parts:
        parts.insert(0, title)
    excerpt = "\n".join(dict.fromkeys(parts))[:5600]
    return excerpt if excerpt and collection_topics(scope, excerpt, tags) else ""
