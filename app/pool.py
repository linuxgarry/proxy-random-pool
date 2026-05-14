"""代理池管理：按 latency 排序、CSV 持久化、失败计数淘汰。"""

from __future__ import annotations

import asyncio
import csv
import logging
import os
import random
from datetime import datetime, timezone
from itertools import cycle
from pathlib import Path

from .config import config
from .fetcher import VerifiedProxy

logger = logging.getLogger(__name__)


class ProxyPool:
    def __init__(self, csv_path: str | None = None) -> None:
        self.csv_path = csv_path or config.csv_path
        self._proxies: list[VerifiedProxy] = []
        self._lock = asyncio.Lock()
        self._cursor = 0
        self.last_refresh: str | None = None
        self.next_refresh: str | None = None

    async def replace(self, proxies: list[VerifiedProxy]) -> None:
        async with self._lock:
            self._proxies = sorted(proxies, key=lambda p: p.latency_ms)
            self._cursor = 0
            self.last_refresh = datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        self._persist()

    def size(self) -> int:
        return len(self._proxies)

    def list(
        self, proto: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[VerifiedProxy]:
        items = self._proxies
        if proto:
            items = [p for p in items if p.proto == proto]
        return items[offset : offset + limit]

    def random(self, proto: str | None = None) -> VerifiedProxy | None:
        items = self._proxies
        if proto:
            items = [p for p in items if p.proto == proto]
        if not items:
            return None
        return random.choice(items)

    def next(self, proto: str | None = None) -> VerifiedProxy | None:
        items = self._proxies
        if proto:
            items = [p for p in items if p.proto == proto]
        if not items:
            return None
        idx = self._cursor % len(items)
        self._cursor = (self._cursor + 1) % max(len(items), 1)
        return items[idx]

    def report_failure(self, proxy: VerifiedProxy) -> None:
        for p in self._proxies:
            if p.host == proxy.host and p.port == proxy.port and p.proto == proxy.proto:
                p.fail_count += 1
                if p.fail_count >= config.max_fail_count:
                    self._proxies.remove(p)
                    logger.info(
                        "evicted %s after %d failures", p.url(), p.fail_count
                    )
                break

    def _persist(self) -> None:
        path = Path(self.csv_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["proto", "host", "port", "latency_ms", "last_check", "fail_count"])
            for p in self._proxies:
                w.writerow(
                    [p.proto, p.host, p.port, p.latency_ms, p.last_check, p.fail_count]
                )
        os.replace(tmp, path)
        logger.info("persisted %d proxies to %s", len(self._proxies), path)

    def load_from_csv(self) -> int:
        path = Path(self.csv_path)
        if not path.exists():
            return 0
        loaded: list[VerifiedProxy] = []
        with path.open("r", encoding="utf-8", newline="") as f:
            r = csv.DictReader(f)
            for row in r:
                try:
                    loaded.append(
                        VerifiedProxy(
                            proto=row["proto"],
                            host=row["host"],
                            port=int(row["port"]),
                            latency_ms=int(row["latency_ms"]),
                            last_check=row["last_check"],
                            fail_count=int(row.get("fail_count", 0)),
                        )
                    )
                except (KeyError, ValueError):
                    continue
        self._proxies = sorted(loaded, key=lambda p: p.latency_ms)
        logger.info("loaded %d proxies from %s", len(loaded), path)
        return len(loaded)


pool = ProxyPool()
