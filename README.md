# 🎯 proxy-random-pool

> 自动聚合 GitHub 公开代理源、定时验证可用性、提供轮询网关和动态端口绑定的 Docker 化代理池服务。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED.svg)

## ✨ 功能特性

| 模块 | 说明 |
| --- | --- |
| 🕷️ 自动抓取 | 每 30 分钟从 GitHub 公开代理源拉取最新列表（http / socks4 / socks5） |
| ✅ 双重验证 | HTTP `/generate_204` + HTTPS `/generate_204` 双层验证，过滤伪装代理 |
| 📊 测速排序 | 记录每个代理的实际延迟，按 latency 排序优先派发 |
| 💾 持久化 | 可用代理写入 `data/proxies.csv`，重启即时恢复 |
| 🔄 轮询网关 | `localhost:1080` 暴露 HTTP/HTTPS 代理，每个请求自动换上游 |
| 🎯 动态绑定 | `GET /proxy/{port}` 把代理绑定到 10000-19999 之间的本地端口 |
| 🔁 自动换代理 | 重复调用 `/proxy/{port}` 立刻切换上游 |
| ⏰ 闲置回收 | 端口闲置 10 分钟自动释放 |
| 📡 REST API | `/stats` `/pool` `/health` 实时查询池状态 |

## 🚀 快速开始

```bash
git clone https://github.com/<YOUR_USERNAME>/proxy-random-pool.git
cd proxy-random-pool
docker compose up -d
```

容器启动后大约 1-2 分钟完成首轮抓取，之后即可使用：

```bash
# 用轮询网关 (每个请求换上游)
curl -x http://localhost:1080 https://www.gstatic.com/generate_204 -v

# 查看池状态
curl http://localhost:8080/stats

# 给端口 12345 绑定一个随机代理
curl http://localhost:8080/proxy/12345

# 用刚绑定的代理
curl -x http://localhost:12345 https://www.gstatic.com/generate_204 -v

# 想换一个？再调一次同样的端点
curl http://localhost:8080/proxy/12345
```

## 📡 API 文档

### `GET /health` — 健康检查

```bash
$ curl http://localhost:8080/health
{"status":"ok"}
```

### `GET /stats` — 池状态

```bash
$ curl http://localhost:8080/stats
{
  "available": 156,
  "active_bindings": 3,
  "last_refresh": "2026-05-15T03:00:00Z",
  "next_refresh": "2026-05-15T03:30:00Z",
  "bind_port_range": [10000, 19999],
  "gateway_port": 1080,
  "api_port": 8080
}
```

### `GET /pool` — 列出可用代理（分页）

| 查询参数 | 说明 | 默认 |
| --- | --- | --- |
| `proto` | 协议过滤 (`http` / `socks4` / `socks5`) | 全部 |
| `limit` | 返回条数 | 50 |
| `offset` | 偏移量 | 0 |

```bash
$ curl "http://localhost:8080/pool?proto=socks5&limit=3"
{
  "total": 156,
  "count": 3,
  "items": [
    {"proto":"socks5","host":"1.2.3.4","port":1080,"latency_ms":234,"last_check":"2026-05-15T03:00:00Z","fail_count":0},
    {"proto":"socks5","host":"5.6.7.8","port":4145,"latency_ms":287,"last_check":"2026-05-15T03:00:00Z","fail_count":0},
    {"proto":"socks5","host":"9.10.11.12","port":1080,"latency_ms":312,"last_check":"2026-05-15T03:00:00Z","fail_count":0}
  ]
}
```

### `GET /proxy/{port}` — 绑定代理到端口

> port 必须在 `[10000, 19999]` 区间。重复调用会替换原绑定。

```bash
$ curl http://localhost:8080/proxy/12345
{
  "port": 12345,
  "upstream": "socks5://1.2.3.4:1080",
  "latency_ms": 234,
  "expires_at": "2026-05-15T03:40:00Z",
  "ttl_seconds": 600,
  "usage": "curl -x http://localhost:12345 https://www.gstatic.com/generate_204"
}
```

### `GET /proxy/{port}/release` — 主动释放

```bash
$ curl http://localhost:8080/proxy/12345/release
{"released":true,"port":12345}
```

### 轮询网关 `localhost:1080`

不是 REST API，是标准的 HTTP/HTTPS 代理端口，按 `curl -x` 用法接入即可。每个进入的请求都会换一个上游代理转发，失败自动重试下一个（最多 3 次）。

```bash
curl -x http://localhost:1080 https://api.ipify.org
# 多调几次会看到不同的出口 IP ✨
```

## 🏗️ 架构图

```mermaid
flowchart LR
    subgraph Sources["📚 GitHub 代理源"]
        S1[TheSpeedX]
        S2[monosans]
        S3[hookzof]
        S4[ShiftyTR]
        S5[proxifly]
        S6[...]
    end

    subgraph Core["🧠 proxy-random-pool 容器"]
        F[🕷️ Fetcher<br/>定时抓取]
        V[✅ Verifier<br/>HTTP+HTTPS 双验]
        P[(📦 ProxyPool<br/>按延迟排序)]
        CSV[(💾 data/proxies.csv)]

        F --> V --> P
        P <--> CSV

        G[🔄 Gateway<br/>:1080]
        B[🎯 Binder<br/>:10000-19999]
        A[📡 API<br/>:8080]

        P --> G
        P --> B
        P --> A
    end

    subgraph Clients["👤 客户端"]
        C1[curl/python/...]
    end

    Sources -.30 分钟拉一次.-> F
    C1 -- "curl -x :1080" --> G
    C1 -- "GET /proxy/12345" --> A
    A -- "动态起 server" --> B
    C1 -- "curl -x :12345" --> B
```

## ⚙️ 配置说明

所有配置通过环境变量传入，docker-compose.yml 里改即可：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `REFRESH_INTERVAL` | `1800` | 抓取间隔秒数 |
| `VERIFY_TIMEOUT` | `6` | 单代理验证超时秒数 |
| `VERIFY_CONCURRENCY` | `300` | 并发验证数 |
| `BIND_PORT_MIN` | `10000` | 动态绑定端口下限 |
| `BIND_PORT_MAX` | `19999` | 动态绑定端口上限 |
| `BIND_TTL` | `600` | 端口闲置回收秒数 |
| `GATEWAY_PORT` | `1080` | 轮询网关端口 |
| `API_PORT` | `8080` | 管理 API 端口 |
| `TEST_URL_HTTP` | `http://www.gstatic.com/generate_204` | HTTP 验证目标 |
| `TEST_URL_HTTPS` | `https://www.gstatic.com/generate_204` | HTTPS 验证目标 |
| `MAX_FAIL_COUNT` | `3` | 上游失败几次后从池中淘汰 |
| `GATEWAY_RETRIES` | `3` | 网关单请求重试次数 |

## 📚 代理源致谢

本项目所有代理来自以下公开 GitHub 仓库，**所有权益归原作者**。如果你觉得这些项目有用，请去给他们点 star 🌟

### HTTP 代理

| 仓库 | 维护者 | License |
| --- | --- | --- |
| [TheSpeedX/PROXY-List](https://github.com/TheSpeedX/PROXY-List) | TheSpeedX | MIT |
| [monosans/proxy-list](https://github.com/monosans/proxy-list) | monosans | CC0-1.0 |
| [clarketm/proxy-list](https://github.com/clarketm/proxy-list) | clarketm | MIT |
| [ShiftyTR/Proxy-List](https://github.com/ShiftyTR/Proxy-List) | ShiftyTR | MIT |
| [proxifly/free-proxy-list](https://github.com/proxifly/free-proxy-list) | proxifly | MIT |
| [roosterkid/openproxylist](https://github.com/roosterkid/openproxylist) | roosterkid | - |
| [zloi-user/hideip.me](https://github.com/zloi-user/hideip.me) | zloi-user | - |
| [ALIILAPRO/Proxy](https://github.com/ALIILAPRO/Proxy) | ALIILAPRO | MIT |
| [mmpx12/proxy-list](https://github.com/mmpx12/proxy-list) | mmpx12 | GPL-3.0 |
| [sunny9577/proxy-scraper](https://github.com/sunny9577/proxy-scraper) | sunny9577 | MIT |

### SOCKS4 代理

| 仓库 | 维护者 | License |
| --- | --- | --- |
| [TheSpeedX/PROXY-List](https://github.com/TheSpeedX/PROXY-List) | TheSpeedX | MIT |
| [monosans/proxy-list](https://github.com/monosans/proxy-list) | monosans | CC0-1.0 |
| [ShiftyTR/Proxy-List](https://github.com/ShiftyTR/Proxy-List) | ShiftyTR | MIT |
| [proxifly/free-proxy-list](https://github.com/proxifly/free-proxy-list) | proxifly | MIT |
| [roosterkid/openproxylist](https://github.com/roosterkid/openproxylist) | roosterkid | - |
| [zloi-user/hideip.me](https://github.com/zloi-user/hideip.me) | zloi-user | - |
| [ALIILAPRO/Proxy](https://github.com/ALIILAPRO/Proxy) | ALIILAPRO | MIT |
| [mmpx12/proxy-list](https://github.com/mmpx12/proxy-list) | mmpx12 | GPL-3.0 |

### SOCKS5 代理

| 仓库 | 维护者 | License |
| --- | --- | --- |
| [TheSpeedX/PROXY-List](https://github.com/TheSpeedX/PROXY-List) | TheSpeedX | MIT |
| [monosans/proxy-list](https://github.com/monosans/proxy-list) | monosans | CC0-1.0 |
| [hookzof/socks5_list](https://github.com/hookzof/socks5_list) | hookzof | MIT |
| [ShiftyTR/Proxy-List](https://github.com/ShiftyTR/Proxy-List) | ShiftyTR | MIT |
| [proxifly/free-proxy-list](https://github.com/proxifly/free-proxy-list) | proxifly | MIT |
| [roosterkid/openproxylist](https://github.com/roosterkid/openproxylist) | roosterkid | - |
| [zloi-user/hideip.me](https://github.com/zloi-user/hideip.me) | zloi-user | - |
| [ALIILAPRO/Proxy](https://github.com/ALIILAPRO/Proxy) | ALIILAPRO | MIT |
| [mmpx12/proxy-list](https://github.com/mmpx12/proxy-list) | mmpx12 | GPL-3.0 |

> 想新增代理源？欢迎 PR 修改 `app/fetcher.py` 中的 `SOURCES` 字典。

## 🐳 部署说明

### 用 docker compose（推荐）

```bash
docker compose up -d            # 启动
docker compose logs -f          # 看日志
docker compose down             # 停止
docker compose pull && docker compose up -d  # 更新
```

### 直接 docker 跑

```bash
docker build -t proxy-random-pool .
docker run -d \
  --name proxy-random-pool \
  -p 1080:1080 \
  -p 8080:8080 \
  -p 10000-19999:10000-19999 \
  -v $(pwd)/data:/app/data \
  proxy-random-pool
```

### 本地裸跑（开发）

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python -m app.main
```

## ❓ 常见问题

**Q: 可用率为什么只有 8-15%？**
A: 免费代理的本质就这样。这些代理大多是开放转发被扫出来的，寿命短、不稳定。本项目用 HTTP+HTTPS 双重验证 + gstatic /generate_204 端点（比 httpbin 稳很多），可用率会比单层验证高一倍左右，但也只能到这个量级。

**Q: 我的目标网站把这些 IP 都风控了怎么办？**
A: 这些 IP 是大家共用的，被风控很正常。免费代理只适合做轻度抓取/测试。生产场景请用付费代理服务商（Bright Data、Oxylabs、Smartproxy 等）。

**Q: 10000-19999 这一万个端口都映射出来会不会很重？**
A: docker-compose 启动会预留这个端口段，但 asyncio 是真正用到才会监听，空闲端口没有开销。如果嫌端口段太大可以用 `BIND_PORT_MIN/MAX` 缩小。

**Q: 数据持久化在哪？**
A: `./data/proxies.csv`。容器重启后会先加载这个文件，不用等首轮抓取。

**Q: 怎么手动触发刷新？**
A: 现在没暴露这个端点（怕被滥用）。重启容器就行，启动时会立即跑一轮。

**Q: 支持上游代理认证（user:pass）吗？**
A: 暂不支持。免费源都是开放代理，有需求可以扩展 `parse_line` 解析 `user:pass@host:port` 格式。

## ⚠️ 免责声明

- 🎓 本项目**仅用于学习、研究和合法的网络爬虫场景**。
- 🚫 请勿用于扫描他人系统、破解、规避 IP 封禁、暴力请求等任何非法或违反目标网站服务条款的行为。
- 📜 使用本项目即表示你已阅读并同意遵守你所在地区的法律法规（包括但不限于《中华人民共和国网络安全法》《数据安全法》等）。
- 🌍 所有代理来自第三方公开列表，本项目不拥有也不维护这些代理，**对其可用性、安全性、合法性不做任何担保**。
- 🔒 不要通过这些代理传输敏感信息（账号密码、银行卡、token 等），免费代理可能会嗅探流量。
- ⚖️ 使用本项目造成的一切后果由使用者自行承担。

## 📝 License

[MIT](LICENSE) © 2026 proxy-random-pool contributors

## 🚧 发布到自己的 GitHub

```bash
git init                                         # 已经 init 过了 跳过即可
git add .
git commit -m "feat: initial release"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/proxy-random-pool.git
git push -u origin main
```

---

🌟 **如果这个项目帮到了你，请给上面那些代理源仓库都点个 star，他们才是真的英雄。**
