"""通过上游代理打开到目标 host:port 的 TCP 隧道。

支持 HTTP CONNECT、SOCKS4、SOCKS5。返回 (reader, writer) 后由调用方双向 pipe。
"""

from __future__ import annotations

import asyncio
import socket
import struct

from .fetcher import VerifiedProxy


async def _http_connect(
    proxy: VerifiedProxy, host: str, port: int, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy.host, proxy.port), timeout=timeout
    )
    req = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n"
    writer.write(req.encode("latin-1"))
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    if b" 200 " not in line:
        writer.close()
        raise ConnectionError(f"HTTP CONNECT failed: {line!r}")
    # drain remaining headers
    while True:
        h = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if h in (b"\r\n", b"\n", b""):
            break
    return reader, writer


async def _socks5(
    proxy: VerifiedProxy, host: str, port: int, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy.host, proxy.port), timeout=timeout
    )
    # greeting: no auth
    writer.write(b"\x05\x01\x00")
    await writer.drain()
    resp = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
    if resp[0] != 0x05 or resp[1] != 0x00:
        writer.close()
        raise ConnectionError(f"SOCKS5 greeting failed: {resp!r}")
    # connect request, ATYP=domain
    host_b = host.encode("idna")
    if len(host_b) > 255:
        writer.close()
        raise ConnectionError("hostname too long")
    req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack("!H", port)
    writer.write(req)
    await writer.drain()
    head = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
    if head[1] != 0x00:
        writer.close()
        raise ConnectionError(f"SOCKS5 connect rejected: rep={head[1]}")
    atyp = head[3]
    if atyp == 0x01:
        await asyncio.wait_for(reader.readexactly(4 + 2), timeout=timeout)
    elif atyp == 0x03:
        ln = (await asyncio.wait_for(reader.readexactly(1), timeout=timeout))[0]
        await asyncio.wait_for(reader.readexactly(ln + 2), timeout=timeout)
    elif atyp == 0x04:
        await asyncio.wait_for(reader.readexactly(16 + 2), timeout=timeout)
    return reader, writer


async def _socks4(
    proxy: VerifiedProxy, host: str, port: int, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    # SOCKS4a: 0.0.0.x then domain string after userid null
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy.host, proxy.port), timeout=timeout
    )
    try:
        ip = socket.inet_aton(host)
        domain = b""
    except OSError:
        ip = b"\x00\x00\x00\x01"
        domain = host.encode("idna") + b"\x00"
    req = b"\x04\x01" + struct.pack("!H", port) + ip + b"\x00" + domain
    writer.write(req)
    await writer.drain()
    resp = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
    if resp[1] != 0x5A:
        writer.close()
        raise ConnectionError(f"SOCKS4 connect rejected: code={resp[1]}")
    return reader, writer


async def open_upstream_tunnel(
    proxy: VerifiedProxy, host: str, port: int, timeout: float = 6.0
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if proxy.proto in ("http", "https"):
        return await _http_connect(proxy, host, port, timeout)
    if proxy.proto == "socks5":
        return await _socks5(proxy, host, port, timeout)
    if proxy.proto == "socks4":
        return await _socks4(proxy, host, port, timeout)
    raise ValueError(f"unsupported proto: {proxy.proto}")
