"""管理 API (端口 8080)。"""

from __future__ import annotations

import logging
from aiohttp import web

from .binder import PortBinder
from .config import config
from .pool import ProxyPool

logger = logging.getLogger(__name__)


def build_app(pool: ProxyPool, binder: PortBinder) -> web.Application:
    app = web.Application()

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def stats(_: web.Request) -> web.Response:
        return web.json_response(
            {
                "available": pool.size(),
                "active_bindings": binder.count(),
                "last_refresh": pool.last_refresh,
                "next_refresh": pool.next_refresh,
                "bind_port_range": [config.bind_port_min, config.bind_port_max],
                "gateway_port": config.gateway_port,
                "api_port": config.api_port,
            }
        )

    async def list_pool(req: web.Request) -> web.Response:
        proto = req.query.get("proto")
        try:
            limit = int(req.query.get("limit", "50"))
            offset = int(req.query.get("offset", "0"))
        except ValueError:
            return web.json_response({"error": "invalid limit/offset"}, status=400)
        items = pool.list(proto=proto, limit=limit, offset=offset)
        return web.json_response(
            {
                "total": pool.size(),
                "count": len(items),
                "items": [
                    {
                        "proto": p.proto,
                        "host": p.host,
                        "port": p.port,
                        "latency_ms": p.latency_ms,
                        "last_check": p.last_check,
                        "fail_count": p.fail_count,
                    }
                    for p in items
                ],
            }
        )

    async def bind_port(req: web.Request) -> web.Response:
        try:
            port = int(req.match_info["port"])
        except (KeyError, ValueError):
            return web.json_response({"error": "invalid port"}, status=400)
        if not binder.in_range(port):
            return web.json_response(
                {
                    "error": (
                        f"port out of range "
                        f"[{config.bind_port_min}-{config.bind_port_max}]"
                    )
                },
                status=400,
            )
        try:
            binding = await binder.bind(port)
        except OSError as e:
            return web.json_response(
                {"error": f"failed to bind port {port}: {e}"}, status=500
            )
        if binding is None:
            return web.json_response(
                {"error": "no proxy available"}, status=503
            )
        return web.json_response(
            {
                "port": binding.port,
                "upstream": binding.upstream.url(),
                "latency_ms": binding.upstream.latency_ms,
                "expires_at": binding.expires_at(config.bind_ttl),
                "ttl_seconds": config.bind_ttl,
                "usage": (
                    f"curl -x http://localhost:{binding.port} "
                    f"https://www.gstatic.com/generate_204"
                ),
            }
        )

    async def release_port(req: web.Request) -> web.Response:
        try:
            port = int(req.match_info["port"])
        except (KeyError, ValueError):
            return web.json_response({"error": "invalid port"}, status=400)
        ok = await binder.release(port)
        return web.json_response({"released": ok, "port": port})

    async def root(_: web.Request) -> web.Response:
        return web.json_response(
            {
                "name": "proxy-random-pool",
                "endpoints": [
                    "GET /health",
                    "GET /stats",
                    "GET /pool?proto=&limit=&offset=",
                    "GET /proxy/{port}",
                    "GET /proxy/{port}/release",
                ],
                "gateway": f"http://localhost:{config.gateway_port}",
                "bind_range": [config.bind_port_min, config.bind_port_max],
            }
        )

    app.router.add_get("/", root)
    app.router.add_get("/health", health)
    app.router.add_get("/stats", stats)
    app.router.add_get("/pool", list_pool)
    app.router.add_get("/proxy/{port}", bind_port)
    app.router.add_get("/proxy/{port}/release", release_port)
    return app
