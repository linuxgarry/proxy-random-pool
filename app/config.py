"""环境变量配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    refresh_interval: int = _int("REFRESH_INTERVAL", 1800)
    verify_timeout: float = _float("VERIFY_TIMEOUT", 6.0)
    verify_concurrency: int = _int("VERIFY_CONCURRENCY", 300)
    bind_port_min: int = _int("BIND_PORT_MIN", 10000)
    bind_port_max: int = _int("BIND_PORT_MAX", 19999)
    bind_ttl: int = _int("BIND_TTL", 600)
    gateway_port: int = _int("GATEWAY_PORT", 1080)
    api_port: int = _int("API_PORT", 8080)
    test_url_http: str = os.environ.get("TEST_URL_HTTP", "http://www.gstatic.com/generate_204")
    test_url_https: str = os.environ.get("TEST_URL_HTTPS", "https://www.gstatic.com/generate_204")
    csv_path: str = os.environ.get("CSV_PATH", "/app/data/proxies.csv")
    max_fail_count: int = _int("MAX_FAIL_COUNT", 3)
    gateway_retries: int = _int("GATEWAY_RETRIES", 3)


config = Config()
