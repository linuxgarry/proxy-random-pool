"""动态端口绑定。

GET /proxy/{port} 时为该 port 分配一个上游代理，启动一个 asyncio TCP server
监听该 port 并把流量转发给该上游。重复调用会替换上游。闲置超时自动回收。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from .config import config
from .fetcher import VerifiedProxy
from .pool import ProxyPool
from .upstream import open_upstream_tunnel

logger = logging.getLogger(__name__)


@dataclass
class Binding:
    port: int
    upstream: VerifiedProxy
    server: asyncio.AbstractServer
    created_at: float
    last_active: float

    def expires_at(self, ttl: int) -> str:
        dt = datetime.fromtimestamp(self.last_active + ttl, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class PortBinder:
    def __init__(self, pool: ProxyPool) -> None:
        self.pool = pool
        self._bindings: dict[int, Binding] = {}
        self._lock = asyncio.Lock()
        self._reaper_task: asyncio.Task | None = None

    def in_range(self, port: int) -> bool:
        return config.bind_port_min <= port <= config.bind_port_max

    async def bind(self, port: int) -> Binding | None:
        if not self.in_range(port):
            raise ValueError(
                f"port {port} out of range [{config.bind_port_min}-{config.bind_port_max}]"
            )

        async with self._lock:
            old = self._bindings.pop(port, None)
        if old is not None:
            await self._close_server(old.server)

        upstream = self.pool.random()
        if upstream is None:
            return None

        async def handler(
            r: asyncio.StreamReader, w: asyncio.StreamWriter
        ) -> None:
            await self._handle_dynamic(port, r, w)

        try:
            server = await asyncio.start_server(handler, host="0.0.0.0", port=port)
        except OSError as e:
            logger.warning("bind port=%d failed: %s", port, e)
            raise

        now = time.time()
        binding = Binding(
            port=port,
            upstream=upstream,
            server=server,
            created_at=now,
            last_active=now,
        )
        async with self._lock:
            self._bindings[port] = binding
        logger.info("bound port=%d -> %s", port, upstream.url())
        return binding

    async def release(self, port: int) -> bool:
        async with self._lock:
            b = self._bindings.pop(port, None)
        if b is None:
            return False
        await self._close_server(b.server)
        logger.info("released port=%d", port)
        return True

    def get(self, port: int) -> Binding | None:
        return self._bindings.get(port)

    def all(self) -> list[Binding]:
        return list(self._bindings.values())

    def count(self) -> int:
        return len(self._bindings)

    async def _close_server(self, server: asyncio.AbstractServer) -> None:
        try:
            server.close()
            await server.wait_closed()
        except Exception:
            pass

    async def _handle_dynamic(
        self,
        port: int,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        binding = self._bindings.get(port)
        if binding is None:
            client_writer.close()
            return

        binding.last_active = time.time()

        # 复用 gateway 的 head-parse 逻辑
        from .gateway import _read_request_head, _pipe, _parse_host_port

        head_info = await _read_request_head(client_reader)
        if head_info is None:
            client_writer.close()
            return
        head, method, target = head_info

        if method == "CONNECT":
            host, dport = _parse_host_port(target, 443)
        elif target.startswith("http://"):
            rest = target[len("http://"):]
            host_part, _, _ = rest.partition("/")
            host, dport = _parse_host_port(host_part, 80)
        else:
            client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return

        try:
            up_r, up_w = await open_upstream_tunnel(
                binding.upstream, host, dport, timeout=config.verify_timeout
            )
        except Exception as e:
            logger.debug("dynamic port=%d upstream failed: %s", port, e)
            self.pool.report_failure(binding.upstream)
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return

        if method == "CONNECT":
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
        else:
            up_w.write(head)
            await up_w.drain()

        binding.last_active = time.time()
        await asyncio.gather(
            _pipe(client_reader, up_w),
            _pipe(up_r, client_writer),
            return_exceptions=True,
        )

    async def start_reaper(self) -> None:
        if self._reaper_task is not None:
            return
        self._reaper_task = asyncio.create_task(self._reap_loop())

    async def stop(self) -> None:
        if self._reaper_task:
            self._reaper_task.cancel()
            try:
                await self._reaper_task
            except asyncio.CancelledError:
                pass
        for b in list(self._bindings.values()):
            await self._close_server(b.server)
        self._bindings.clear()

    async def _reap_loop(self) -> None:
        ttl = config.bind_ttl
        while True:
            try:
                await asyncio.sleep(30)
                now = time.time()
                expired = [
                    p for p, b in self._bindings.items() if now - b.last_active > ttl
                ]
                for p in expired:
                    await self.release(p)
                    logger.info("reaped idle port=%d", p)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("reaper error: %s", e)
