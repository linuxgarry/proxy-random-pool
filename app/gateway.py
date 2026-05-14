"""1080 端口轮询 HTTP/HTTPS 代理网关。

每个进入的请求从池中选一个上游代理转发。HTTPS 通过 CONNECT 隧道，
HTTP 通过普通转发。失败自动切下一个上游 (最多 N 次)。
"""

from __future__ import annotations

import asyncio
import logging

from .config import config
from .pool import ProxyPool
from .upstream import open_upstream_tunnel

logger = logging.getLogger(__name__)


async def _read_request_head(reader: asyncio.StreamReader) -> tuple[bytes, str, str] | None:
    """读取直到 \r\n\r\n，返回 (raw, method, target)"""
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = await reader.read(4096)
        if not chunk:
            return None
        buf.extend(chunk)
        if len(buf) > 64 * 1024:
            return None
    head = bytes(buf)
    first_line = head.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
    parts = first_line.split(" ")
    if len(parts) < 3:
        return None
    return head, parts[0].upper(), parts[1]


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            dst.write(chunk)
            await dst.drain()
    except Exception:
        pass
    finally:
        try:
            dst.close()
        except Exception:
            pass


def _parse_host_port(target: str, default_port: int) -> tuple[str, int]:
    if ":" in target:
        host, _, p = target.rpartition(":")
        try:
            return host, int(p)
        except ValueError:
            return target, default_port
    return target, default_port


async def _handle_one(
    pool: ProxyPool,
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
) -> None:
    head_info = await _read_request_head(client_reader)
    if head_info is None:
        client_writer.close()
        return
    head, method, target = head_info

    if method == "CONNECT":
        host, port = _parse_host_port(target, 443)
    else:
        # 形如 http://example.com/path
        if target.startswith("http://"):
            rest = target[len("http://") :]
            host_part, _, _ = rest.partition("/")
            host, port = _parse_host_port(host_part, 80)
        else:
            client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return

    last_err: str | None = None
    for attempt in range(config.gateway_retries):
        proxy = pool.next()
        if proxy is None:
            client_writer.write(b"HTTP/1.1 503 No Proxy Available\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return

        try:
            up_reader, up_writer = await open_upstream_tunnel(
                proxy, host, port, timeout=config.verify_timeout
            )
        except Exception as e:
            last_err = f"{proxy.url()} -> {e}"
            pool.report_failure(proxy)
            continue

        if method == "CONNECT":
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
        else:
            up_writer.write(head)
            await up_writer.drain()

        await asyncio.gather(
            _pipe(client_reader, up_writer),
            _pipe(up_reader, client_writer),
            return_exceptions=True,
        )
        return

    logger.warning("gateway exhausted retries: %s", last_err)
    try:
        client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        await client_writer.drain()
    except Exception:
        pass
    client_writer.close()


async def start_gateway(pool: ProxyPool, port: int | None = None) -> asyncio.AbstractServer:
    port = port or config.gateway_port

    async def handler(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            await _handle_one(pool, r, w)
        except Exception as e:
            logger.debug("gateway handler error: %s", e)
            try:
                w.close()
            except Exception:
                pass

    server = await asyncio.start_server(handler, host="0.0.0.0", port=port)
    logger.info("polling gateway listening on 0.0.0.0:%d", port)
    return server
