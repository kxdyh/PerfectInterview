import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from datetime import date, timedelta
from hashlib import sha256

import httpx

from app.core.config import settings
from app.services.qwen.dashscope_client import DashScopeClient, ModelError
from app.services.questions.bank import QuestionBank
from app.services.questions.collector import BOT, CommunitySources, SourceError
from app.services.questions.curation import curate
from app.services.questions.discovery import Discovery, SourceCoverage
from app.services.questions.source_types import Candidate
from app.services.questions.technical_collection import collect_technical_communities, collect_technical_documents
from app.services.questions.topics import collection_topics


async def run(args: argparse.Namespace) -> int:
    bank = QuestionBank(settings.interview_bank_path)
    bank.initialize()
    if args.status:
        print(json.dumps(bank.stats(), ensure_ascii=False))
        return 0
    has_key = bool(settings.dashscope_api_key and settings.dashscope_api_key != "your_dashscope_api_key_here")
    if args.category == "interview" and not has_key:
        print("请先在项目根目录的 .env 配置 DASHSCOPE_API_KEY。", file=sys.stderr)
        return 1
    collect_interviews = has_key and args.category != "technical"

    tags = tuple(bank.get_tags())
    scope_key = f"year-v1:{args.archive}:{args.discussion_only}\n"
    filter_key = sha256((scope_key + "\n".join(tag.casefold() for tag in tags)).encode()).hexdigest()[:16]
    if collect_interviews and args.recheck:
        bank.recheck(filter_key)
    stamp = bank.start_run()
    scanned = posts = inserted = attempted = 0
    since = date.today() - timedelta(days=365)
    available = asyncio.Event()
    notices = set()
    discovery = None
    technical_reports = []

    def enqueue(pages: list[Candidate]) -> None:
        bank.enqueue(filter_key, pages)
        available.set()

    def coverage() -> list[dict]:
        reports = [dict(asdict(entry), category="technical") for entry in technical_reports]
        if discovery is None:
            return reports
        pending = bank.pending_counts(filter_key)
        for entry in discovery.coverage.values():
            entry.pending = pending.get(entry.name, 0)
        for host, (reason, retry_at) in discovery.sources.stopped.items():
            entry = discovery.report(host)
            entry.note = reason
            entry.cooldown_until = retry_at.isoformat() if retry_at else None
        return reports + [dict(asdict(entry), category="interview") for entry in discovery.coverage.values()]

    def update_technical_progress(reports: list[SourceCoverage]) -> None:
        nonlocal technical_reports
        technical_reports = reports
        bank.update_run(
            stamp, sum(entry.read for entry in reports), sum(entry.matched for entry in reports),
            sum(entry.inserted for entry in reports), coverage(),
        )

    try:
        async with (
            httpx.AsyncClient(
                headers={"User-Agent": BOT + "/1.0", "Accept-Language": "zh-CN"},
                timeout=httpx.Timeout(13, connect=8), limits=httpx.Limits(max_connections=12),
            ) as web,
            httpx.AsyncClient(timeout=55) as cloud,
        ):
            sources = CommunitySources(web, bank)
            ai = DashScopeClient(settings.dashscope_api_key, settings.chat_endpoint, settings.dashscope_chat_model, cloud)
            if args.category != "interview":
                technical_reports = await collect_technical_communities(
                    sources, bank, tags, ai=ai, limit=args.limit or 72, recheck=args.recheck,
                    on_progress=update_technical_progress,
                )
                technical_reports += await collect_technical_documents(sources, bank, tags)
                scanned += sum(entry.read for entry in technical_reports)
                posts += sum(entry.matched for entry in technical_reports)
                inserted += sum(entry.inserted for entry in technical_reports)
                if not any(entry.discovered or entry.pending for entry in technical_reports):
                    notices.add("当前标签没有匹配的八股来源。")
                elif any(entry.failed for entry in technical_reports):
                    notices.add("部分八股来源读取失败，详见站点覆盖。")
                if any(entry.pending for entry in technical_reports):
                    notices.add("待处理的八股来源将留到下次采集。")
                bank.update_run(stamp, scanned, posts, inserted, coverage())
            discovery_task = None
            if collect_interviews:
                discovery = Discovery(sources, tags, since, enqueue)
                discovery_task = asyncio.create_task(discovery.run(args.archive, args.discussion_only))
                discovery_task.add_done_callback(lambda _: available.set())
            elif args.category == "all":
                notices.add("配置 DASHSCOPE_API_KEY 后可同步提炼公开面经。")
            model_slots = asyncio.Semaphore(3)

            async def collect(candidate: Candidate) -> None:
                nonlocal scanned, posts, inserted
                report = discovery.coverage[candidate.platform]
                try:
                    page = await sources.read(candidate, tags, since)
                except SourceError as exc:
                    report.failed += 1
                    report.note = report.note or str(exc)
                    bank.mark_collected(filter_key, candidate.url, retry=exc.retry, retry_at=exc.retry_at)
                    return
                scanned += 1
                report.read += 1
                report.fallback_read += int(page.fallback_read)
                questions = []
                if page.excerpt:
                    report.matched += 1
                    topics = collection_topics(page.scope, page.excerpt, tags)
                    try:
                        async with model_slots:
                            questions = await curate(ai, page, topics)
                    except ModelError:
                        notices.add("部分页面提炼失败，已安排下次重试。")
                        bank.mark_collected(filter_key, candidate.url, retry=True)
                        return
                new_count = bank.save(page.source, "imported" if questions else "filtered", questions, filter_key)
                posts += bool(questions)
                inserted += new_count
                report.inserted += new_count

            try:
                while discovery_task is not None and (args.limit is None or attempted < args.limit):
                    available.clear()
                    limit = args.scan if args.limit is None else min(args.scan, args.limit - attempted)
                    batch = bank.pending(filter_key, set(sources.stopped), limit)
                    if not batch:
                        if discovery_task.done():
                            await discovery_task
                            break
                        bank.update_run(stamp, scanned, posts, inserted, coverage())
                        await available.wait()
                        continue
                    for offset in range(0, len(batch), 12):
                        block = batch[offset:offset + 12]
                        await asyncio.gather(*(collect(candidate) for candidate in block))
                        attempted += len(block)
                        bank.update_run(stamp, scanned, posts, inserted, coverage())
                    print(f"本轮已读 {scanned} 页，新增 {inserted} 题。", flush=True)
            finally:
                if discovery_task is not None:
                    if not discovery_task.done():
                        discovery_task.cancel()
                    await asyncio.gather(discovery_task, return_exceptions=True)
        if collect_interviews and args.limit is not None and attempted >= args.limit:
            notices.add("已完成指定数量的采集抽查。")
        elif collect_interviews and bank.pending_counts(filter_key):
            notices.add("部分页面待重试，下次将继续采集。")
        elif any(retry_at is not None for _, retry_at in sources.stopped.values()):
            notices.add("部分来源处于冷却期。")
    except (ModelError, SourceError) as exc:
        notices.add(str(exc))
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        bank.update_run(stamp, scanned, posts, inserted, coverage(), finished=True, error=" ".join(sorted(notices)) or None)
    print(json.dumps(bank.stats(), ensure_ascii=False))
    if scanned or any(entry["indexes"] or entry["cooldown_until"] for entry in coverage()):
        return 0
    return int(collect_interviews or bool(technical_reports))


def main() -> None:
    parser = argparse.ArgumentParser(description="更新公开面经和技术八股题库。")
    parser.add_argument("--category", choices=("all", "interview", "technical"), default="all",
                        help="选择同时采集、仅采集面经或仅采集技术八股。")
    parser.add_argument("--scan", type=int, default=36, help="每批处理的面经候选页面数。")
    parser.add_argument("--limit", type=int, help="手动抽查时每类社区候选页面的处理上限。")
    parser.add_argument("--archive", action="store_true", help="从公开面经索引发现社区原帖。")
    parser.add_argument("--recheck", action="store_true", help="重新处理已读的社区文章。")
    parser.add_argument("--discussion-only", action="store_true", help="牛客部分只读取讨论文章。")
    parser.add_argument("--status", action="store_true", help="只显示本地题库和上次更新统计。")
    args = parser.parse_args()
    if not 1 <= args.scan <= 500:
        parser.error("--scan 取值范围为 1 到 500。")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 必须大于 0。")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
