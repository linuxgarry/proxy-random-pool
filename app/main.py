"""程序入口：同时启动 抓取调度 + 1080 网关 + 8080 API + 动态绑定回收。"""

from __future__ import annotations

import asyncio
import logging
import signal

from aiohttp import web

from .api import build_app
from .binder import PortBinder
from .config import config
from .gateway import start_gateway
from .pool import pool
from .scheduler import Scheduler


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


async def amain() -> None:
    _setup_logging()
    log = logging.getLogger("main")

    # 先尝试加载历史 CSV 让服务能立刻提供
    loaded = pool.load_from_csv()
    log.info("loaded %d cached proxies from disk", loaded)

    binder = PortBinder(pool)
    await binder.start_reaper()

    scheduler = Scheduler(pool)
    await scheduler.start()

    gw = await start_gateway(pool)

    api_app = build_app(pool, binder)
    runner = web.AppRunner(api_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", config.api_port)
    await site.start()
    log.info("management API listening on 0.0.0.0:%d", config.api_port)

    stop_event = asyncio.Event()

    def _signal_handler() -> None:
        log.info("shutdown signal received")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    finally:
        log.info("shutting down...")
        await scheduler.stop()
        await binder.stop()
        gw.close()
        await gw.wait_closed()
        await runner.cleanup()
        log.info("bye")


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
