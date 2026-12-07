import asyncio
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import httpx

from app.services.questions.bank import QuestionBank
from app.services.questions.collector import CommunitySources, SourceError
from app.services.questions.source_types import CNBLOGS, JUEJIN, LANGCHAIN_FORUM, NOWCODER, SEGMENTFAULT, community_candidate


class CollectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bank = QuestionBank(Path(directory.name) / "question-bank.sqlite3")
        self.bank.initialize()

    async def test_robots_checks_wildcard_and_declared_rate(self):
        paths = []

        def respond(request):
            paths.append(request.url.path)
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nDisallow: /private/*\n"
                                               "Allow: /private/public$\nCrawl-delay: 0.7\nRequest-rate: 5/4\n")
            return httpx.Response(200, text="公开内容")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            with self.assertRaises(SourceError) as denied:
                await sources.download(f"https://{JUEJIN}/private/closed", 100)
            self.assertFalse(denied.exception.retry)
            self.assertEqual(await sources.download(f"https://{JUEJIN}/private/public", 100), "公开内容")
            self.assertGreaterEqual(sources.request_delay[JUEJIN], 0.8)
        self.assertEqual(paths, ["/robots.txt", "/private/public"])

    async def test_slow_same_host_requests_stay_serial(self):
        active = peak = 0

        async def respond(request):
            nonlocal active, peak
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.65)
                return httpx.Response(200, text="ok")
            finally:
                active -= 1

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            await asyncio.gather(*(sources.download(f"https://{JUEJIN}/post/{index}", 100) for index in range(2)))
        self.assertEqual(peak, 1)
        self.assertGreater(sources.request_delay[JUEJIN], 0.6)

    async def test_retry_after_persists_without_stopping_other_hosts(self):
        requests = []

        def respond(request):
            requests.append((request.url.host, request.url.path))
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            if request.url.host == JUEJIN:
                return httpx.Response(429, headers={"Retry-After": "1200"})
            return httpx.Response(200, text="ok")

        throttled = community_candidate(f"https://{JUEJIN}/post/123")
        healthy = community_candidate(f"https://{CNBLOGS}/author/p/456")
        self.bank.enqueue("filter-a", [throttled, healthy])
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            with self.assertRaises(SourceError) as limited:
                await sources.download(throttled.url, 100)
            deadline = limited.exception.retry_at
            self.assertAlmostEqual((deadline - datetime.now(timezone.utc)).total_seconds(), 1200, delta=2)
            self.bank.mark_collected("filter-a", throttled.url, retry=True, retry_at=deadline)
            self.assertEqual(self.bank.pending("filter-a", set(), 5), [healthy])
            self.bank.pause_source(JUEJIN, "更短的冷却", deadline - timedelta(minutes=10))

            restarted = CommunitySources(client, QuestionBank(self.bank.path))
            with self.assertRaises(SourceError) as still_limited:
                await restarted.download(throttled.url, 100)
            self.assertEqual(still_limited.exception.retry_at, deadline)
            self.assertEqual(await restarted.download(healthy.url, 100), "ok")
        self.assertEqual([path for host, path in requests if host == JUEJIN], ["/robots.txt", "/post/123"])

    async def test_unavailable_denied_and_challenge_responses_pause_collection(self):
        specified = (datetime.now(timezone.utc) + timedelta(minutes=15)).replace(microsecond=0)

        def respond(request):
            if request.url.host == NOWCODER:
                return httpx.Response(200, headers={"CF-Mitigated": "challenge"}, text="验证页面")
            if request.url.host == CNBLOGS:
                return httpx.Response(403)
            if request.url.host == SEGMENTFAULT:
                return httpx.Response(202, headers={"X-Amzn-Waf-Action": "challenge"})
            if request.url.host == LANGCHAIN_FORUM:
                return httpx.Response(429, headers={"Retry-After": "invalid"})
            return httpx.Response(503, headers={"Retry-After": format_datetime(specified, usegmt=True)})

        hosts = (JUEJIN, CNBLOGS, NOWCODER, SEGMENTFAULT, LANGCHAIN_FORUM)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            results = await asyncio.gather(
                *(sources.download(f"https://{host}/", 100) for host in hosts),
                return_exceptions=True,
            )
        self.assertTrue(all(isinstance(result, SourceError) for result in results))
        self.assertEqual(results[0].retry_at, specified)
        for result in results[1:4]:
            remaining = result.retry_at - datetime.now(timezone.utc)
            self.assertAlmostEqual(remaining.total_seconds(), timedelta(hours=6).total_seconds(), delta=2)
        fallback = results[-1].retry_at - datetime.now(timezone.utc)
        self.assertAlmostEqual(fallback.total_seconds(), timedelta(minutes=30).total_seconds(), delta=2)
        self.assertEqual(set(self.bank.active_source_cooldowns()), set(hosts))

    async def test_forbidden_article_does_not_pause_the_whole_host(self):
        def respond(request):
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            if request.url.path == "/post/123":
                return httpx.Response(403)
            return httpx.Response(200, text="ok")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            candidate = community_candidate(f"https://{JUEJIN}/post/123")
            with self.assertRaises(SourceError) as denied:
                await sources.read(candidate, (), date.today())
            self.assertFalse(denied.exception.retry)
            self.assertEqual(await sources.download(f"https://{JUEJIN}/post/456", 100), "ok")
        self.assertFalse(self.bank.active_source_cooldowns())

    async def test_fallback_extracts_recent_gb18030_article_from_the_same_response(self):
        calls = []
        today = date.today()
        raw = f"""<!doctype html><html><head>
            <title>LangGraph 项目面试复盘</title>
            <meta property="article:published_time" content="{today}">
            </head><body><nav>登录与搜索</nav><main><section>
            <h1>LangGraph 项目面试复盘</h1>
            <p>这次技术面试来自一个线上客服项目，主要讨论 LangGraph 的状态管理和工具调用。</p>
            <p>为什么使用 LangGraph 的检查点处理流程中断？描述一下你们实际遇到的中断恢复和重放问题。</p>
            <p>怎样在多租户场景隔离 LangGraph 的状态？面试官接着追问了状态存储和幂等校验机制。</p>
            </section></main><div id="comments"><p>LangGraph 广告群如何加入？</p></div></body></html>"""

        def respond(request):
            calls.append(request.url.path)
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            return httpx.Response(200, headers={"Content-Type": "text/html; charset=gb18030"}, content=raw.encode("gb18030"))

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            sources = CommunitySources(client, self.bank)
            candidate = community_candidate(f"https://{JUEJIN}/post/456")
            page = await sources.read(candidate, ("LangGraph",), today - timedelta(days=365))
        self.assertEqual(calls, ["/robots.txt", "/post/456"])
        self.assertTrue(page.fallback_read)
        self.assertEqual(page.source.published_on, today.isoformat())
        self.assertIn("为什么使用 LangGraph 的检查点处理流程中断？", page.excerpt)
        self.assertNotIn("广告群", page.excerpt)
