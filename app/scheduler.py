"""定时刷新代理池。"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from .config import config
from .fetcher import fetch_and_verify
from .pool import ProxyPool

logger = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, pool: ProxyPool) -> None:
        self.pool = pool
        self._task: asyncio.Task | None = None

    async def refresh_once(self) -> int:
        try:
            verified = await fetch_and_verify()
            await self.pool.replace(verified)
            self.pool.next_refresh = (
                datetime.now(timezone.utc) + timedelta(seconds=config.refresh_interval)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            return len(verified)
        except Exception as e:
            logger.exception("refresh failed: %s", e)
            return 0

    async def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        # 首轮立即跑
        n = await self.refresh_once()
        logger.info("initial refresh: %d working proxies", n)
        while True:
            try:
                await asyncio.sleep(config.refresh_interval)
                n = await self.refresh_once()
                logger.info("scheduled refresh: %d working proxies", n)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.exception("scheduler loop error: %s", e)
                await asyncio.sleep(60)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
