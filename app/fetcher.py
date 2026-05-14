"""抓取 GitHub 公开代理源 + 并发验证。

基于 proxy_fetcher.py 原型扩展：
- 多源并发抓取
- 两级验证 (HTTP 204 + HTTPS 204)
- 记录 latency 和检查时间
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import aiohttp
from aiohttp_socks import ProxyConnector, ProxyType

from .config import config

logger = logging.getLogger(__name__)


SOURCES: dict[str, list[str]] = {
    "http": [
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
        "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
        "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
        "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/http.txt",
        "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt",
        "https://raw.githubusercontent.com/roosterkid/openproxylist/main/HTTPS_RAW.txt",
        "https://raw.githubusercontent.com/zloi-user/hideip.me/main/http.txt",
        "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/http.txt",
        "https://raw.githubusercontent.com/mmpx12/proxy-list/master/http.txt",
        "https://raw.githubusercontent.com/sunny9577/proxy-scraper/master/proxies.txt",
    ],
    "socks4": [
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks4.txt",
        "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks4.txt",
        "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/socks4.txt",
        "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks4/data.txt",
        "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS4_RAW.txt",
        "https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks4.txt",
        "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/socks4.txt",
        "https://raw.githubusercontent.com/mmpx12/proxy-list/master/socks4.txt",
    ],
    "socks5": [
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
        "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
        "https://raw.githubusercontent.com/hookzof/socks5_list/master/proxy.txt",
        "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/socks5.txt",
        "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt",
        "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS5_RAW.txt",
        "https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks5.txt",
        "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/socks5.txt",
        "https://raw.githubusercontent.com/mmpx12/proxy-list/master/socks5.txt",
    ],
}


@dataclass(frozen=True)
class ProxyAddr:
    proto: str
    host: str
    port: int

    def __str__(self) -> str:
        return f"{self.proto}://{self.host}:{self.port}"


@dataclass
class VerifiedProxy:
    proto: str
    host: str
    port: int
    latency_ms: int
    last_check: str
    fail_count: int = 0

    def url(self) -> str:
        return f"{self.proto}://{self.host}:{self.port}"


def parse_line(line: str, proto: str) -> ProxyAddr | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" in line:
        scheme, _, rest = line.partition("://")
        proto = scheme.lower()
        line = rest
    parts = line.split(":")
    if len(parts) < 2:
        return None
    host, port_str = parts[0].strip(), parts[1].strip()
    try:
        port = int(port_str)
    except ValueError:
        return None
    if not host or port <= 0 or port > 65535:
        return None
    return ProxyAddr(proto, host, port)


async def fetch_source(
    session: aiohttp.ClientSession, url: str, proto: str
) -> list[ProxyAddr]:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return []
            text = await resp.text(errors="ignore")
    except Exception as e:
        logger.debug("fetch_source failed url=%s err=%s", url, e)
        return []
    out: list[ProxyAddr] = []
    for line in text.splitlines():
        p = parse_line(line, proto)
        if p:
            out.append(p)
    return out


async def gather_all(protos: list[str]) -> set[ProxyAddr]:
    pool: set[ProxyAddr] = set()
    headers = {"User-Agent": "proxy-random-pool/0.1"}
    async with aiohttp.ClientSession(headers=headers) as session:
        tasks = [
            fetch_source(session, url, proto)
            for proto in protos
            for url in SOURCES.get(proto, [])
        ]
        for batch in await asyncio.gather(*tasks, return_exceptions=False):
            pool.update(batch)
    return pool


def _proxy_type(proto: str) -> ProxyType:
    return {
        "http": ProxyType.HTTP,
        "https": ProxyType.HTTP,
        "socks4": ProxyType.SOCKS4,
        "socks5": ProxyType.SOCKS5,
    }[proto]


async def _check_one_url(proxy: ProxyAddr, url: str, timeout: float) -> int | None:
    try:
        ptype = _proxy_type(proxy.proto)
    except KeyError:
        return None
    connector = ProxyConnector(
        proxy_type=ptype, host=proxy.host, port=proxy.port, rdns=False
    )
    t0 = time.monotonic()
    try:
        async with aiohttp.ClientSession(connector=connector) as s:
            async with s.get(
                url, timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False
            ) as r:
                if r.status == 204:
                    return int((time.monotonic() - t0) * 1000)
    except Exception:
        return None
    return None


async def verify(
    proxy: ProxyAddr, timeout: float, sem: asyncio.Semaphore
) -> VerifiedProxy | None:
    async with sem:
        ms_http = await _check_one_url(proxy, config.test_url_http, timeout)
        if ms_http is None:
            return None
        ms_https = await _check_one_url(proxy, config.test_url_https, timeout)
        if ms_https is None:
            return None
        latency = max(ms_http, ms_https)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return VerifiedProxy(
            proto=proxy.proto,
            host=proxy.host,
            port=proxy.port,
            latency_ms=latency,
            last_check=now,
            fail_count=0,
        )


async def fetch_and_verify(
    protos: list[str] | None = None,
    timeout: float | None = None,
    concurrency: int | None = None,
    limit: int = 0,
) -> list[VerifiedProxy]:
    protos = protos or ["http", "socks4", "socks5"]
    timeout = timeout or config.verify_timeout
    concurrency = concurrency or config.verify_concurrency

    t0 = time.time()
    logger.info("fetching proxy sources protos=%s", protos)
    pool = await gather_all(protos)
    logger.info("aggregated %d unique proxies in %.1fs", len(pool), time.time() - t0)

    candidates = list(pool)
    if limit > 0:
        candidates = candidates[:limit]

    sem = asyncio.Semaphore(concurrency)
    t1 = time.time()
    logger.info(
        "verifying %d proxies (concurrency=%d, timeout=%.1fs)",
        len(candidates),
        concurrency,
        timeout,
    )
    results = await asyncio.gather(*(verify(p, timeout, sem) for p in candidates))
    working = [v for v in results if v is not None]
    logger.info(
        "verified %d/%d in %.1fs",
        len(working),
        len(candidates),
        time.time() - t1,
    )
    working.sort(key=lambda v: v.latency_ms)
    return working
