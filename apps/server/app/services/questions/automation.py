import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.services.questions.bank import QuestionBank, QuestionCategory


class QuestionBankAutomation:
    """Run the project's own daily public-source sync while the API is alive."""

    def __init__(self, bank: QuestionBank, script: Path, project_root: Path) -> None:
        self.bank = bank
        self.script = script
        self.project_root = project_root
        self._run_task: asyncio.Task[None] | None = None
        self._schedule_task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._last_result: dict[str, Any] | None = None

    async def start(self) -> None:
        self._schedule_task = asyncio.create_task(self._schedule_loop())

    async def stop(self) -> None:
        for task in (self._schedule_task, self._run_task):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in (self._schedule_task, self._run_task) if task), return_exceptions=True)

    def wake(self) -> None:
        self._wake.set()

    def status(self) -> dict[str, Any]:
        config = self.bank.automation_settings()
        return {
            **config,
            "running": bool(self._run_task and not self._run_task.done()),
            "nextRunAt": self._next_run(config) if config["enabled"] else None,
            "lastRun": self._last_result,
        }

    def trigger(self, category: QuestionCategory | None = None) -> dict[str, Any]:
        if self._run_task is None or self._run_task.done():
            self._run_task = asyncio.create_task(self._run_once(category))
        return self.status()

    async def _run_once(self, category: QuestionCategory | None) -> None:
        process = None
        try:
            environment = {**os.environ, "PYTHONUTF8": "1"}
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(self.script),
                "--archive",
                "--category", category or "all",
                cwd=str(self.project_root),
                env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await process.communicate()
            output = stdout.decode("utf-8", "replace")
            result = next((self._parse_json(line) for line in reversed(output.splitlines()) if line.strip().startswith("{")), None)
            if process.returncode == 0 and result:
                last_sync = result.get("lastSync") or {}
                deferred = any(source["pending"] or source.get("cooldown_until") for source in last_sync.get("sources", []))
                self._last_result = {"status": "partial" if deferred else "success"}
            else:
                self._last_result = {
                    "status": "failed",
                    "message": "题库采集失败。请查看站点覆盖与服务网络。",
                    "exitCode": process.returncode,
                }
        except asyncio.CancelledError:
            if process and process.returncode is None:
                process.kill()
                await process.communicate()
            raise
        except (OSError, ValueError):
            self._last_result = {"status": "failed", "message": "未能启动题库采集，请检查 Python 环境。"}

    async def _schedule_loop(self) -> None:
        while True:
            config = self.bank.automation_settings()
            if not config["enabled"]:
                self._wake.clear()
                await self._wake.wait()
                continue
            target = datetime.fromisoformat(self._next_run(config))
            delay = max(0.2, (target - datetime.now().astimezone()).total_seconds())
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                self.trigger()

    @staticmethod
    def _parse_json(line: str) -> dict[str, Any] | None:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    @staticmethod
    def _next_run(config: dict[str, Any]) -> str:
        hour, minute = (int(value) for value in str(config["dailyTime"]).split(":"))
        now = datetime.now().astimezone()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target.isoformat(timespec="seconds")
