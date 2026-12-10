<div align="center">

# OpenCode 管理端

**面向企业内网的 OpenCode 桌面端管理与模型计量网关**

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Vue 3](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vue.js&logoColor=white)](https://vuejs.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/badge/License-Private-lightgrey)](#)

[简体中文](README.md) · [English](README.en.md)

</div>

---

## 简介

OpenCode 管理端是企业内网中 **OpenCode 桌面客户端** 的统一管理与计量网关。员工在桌面端发起的每一次模型请求，都会经由本系统转发到内网 LLM 服务，同时完成鉴权、配额控制、用量统计与审计留痕。

它解决的问题：

- **统一入口**：员工无需各自配置上游地址与密钥，安装脚本一键纳管。
- **成本可控**：按用户设置累计 Token 配额与并发上限，超限自动拒绝。
- **配置集中**：系统提示词、Skills、MCP、模型列表由管理员统一维护并自动下发。
- **可审计**：每次调用记录请求摘要、模型、Token 用量与设备来源。

## 功能特性

| 模块 | 能力 |
|---|---|
| 模型网关 | OpenAI 兼容 `/gateway/v1`，多供应商按权重分流，失败自动故障转移 |
| 供应商管理 | 每个供应商可声明自己的模型列表，模型与供应商绑定分流；支持一键探测可用模型 |
| 用户与配额 | 账号管理、Token 累计配额、单用户并发上限、账号启停 |
| 设备纳管 | 一键安装脚本注册设备，单账号单设备，设备令牌可撤销 |
| 配置下发 | 系统提示词、Skills、MCP 统一维护，客户端登录时与每 10 分钟增量同步 |
| 用量统计 | 总览看板、调用明细、按用户/模型/时间维度统计 |
| 审计日志 | 登录、设置变更、配额调整、设备操作全程留痕 |
| 桌面端分发 | 内置安装包下载与一键纳管脚本生成（脚本有效期 7 天） |

## 技术栈

- **后端**：FastAPI + SQLAlchemy 2.0 + PostgreSQL 15，PyJWT 鉴权，httpx 转发
- **前端**：Vue 3 + Element Plus + ECharts + Pinia，Vite 构建，纯静态无外网依赖
- **部署**：Docker Compose（应用 + 数据库），支持完全离线部署

## 架构

```
员工电脑                                     内网服务器
┌─────────────────────┐    模型请求     ┌──────────────────────────┐     ┌──────────────┐
│ OpenCode 桌面端      │ ──────────────► │  OpenCode 管理端          │ ───► │ 内网 LLM 服务 │
│ + opencode.json 网关 │                 │  Web 界面 + 计量网关 + 审计 │ 转发 │ (OpenAI 兼容) │
└─────────────────────┘                 └──────────────────────────┘     └──────────────┘
        │                                          ▲
        │ 下载 exe / 一键配置脚本（注册设备）          │ 管理员/用户浏览器访问
        └──────────────────────────────────────────┘
```

请求链路：

1. 桌面端以设备令牌调用 `POST /gateway/v1/chat/completions`
2. 网关校验设备与账号状态、Token 配额、并发上限
3. 按模型匹配声明了该模型的供应商，按权重随机分流，失败自动切换
4. 注入系统提示词（若请求未携带 system 消息）
5. 转发上游，记录用量与请求摘要，返回响应

## 快速开始

### 方式一：Docker Compose（推荐）

```bash
git clone git@github.com:luoqianyi/OpenCoder.git
cd OpenCoder

cp .env.example .env
# 编辑 .env，至少修改以下两项：
#   ADMIN_PASSWORD=你的管理员密码
#   PG_PASSWORD=你的数据库密码

docker compose up -d --build
docker compose ps          # 等待 STATUS 显示 (healthy)
```

访问 `http://<服务器IP>:8000`，使用 `.env` 中的管理员账号登录。

> 首次启动时 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 用于创建管理员账号，之后修改密码请在页面操作或执行
> `docker exec -it opencode-admin python -m app.reset_admin <新密码>`。

### 方式二：本地开发运行

前置条件：Python 3.10+、Node.js 20+、可用的 PostgreSQL 15。

```bash
# 后端
cd backend
pip install -r requirements.txt
export DATA_DIR=../data
export STATIC_DIR=../frontend/dist
export DATABASE_URL=postgresql+psycopg://opencode:密码@127.0.0.1:5432/opencode
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD=你的密码
python -m uvicorn app.main:app --reload --port 8000

# 前端（另开终端）
cd frontend
npm ci
npm run dev          # 开发模式，Vite 代理到后端
# 或 npm run build   # 产物在 dist/，由后端直接托管
```

### 方式三：纯 Docker 运行（无 docker compose）

适用于内网服务器未安装 docker compose 的场景。

**前提**：已导入 `opencode-admin-1.0.0.tar` 和 `postgres:15-alpine` 镜像，并设置好以下变量值：

| 变量 | 说明 |
|---|---|
| `DB_PASSWORD` | 数据库密码 |
| `ADMIN_PASSWORD` | 管理员密码 |
| `APP_PORT` | 对外端口，默认 8000 |

#### 1. 创建专用网络

```bash
docker network create opencode-net
```

#### 2. 启动数据库容器

```bash
docker run -d \
  --name opencode-db \
  --network opencode-net \
  --security-opt seccomp=unconfined \
  -e POSTGRES_DB=opencode \
  -e POSTGRES_USER=opencode \
  -e POSTGRES_PASSWORD="${DB_PASSWORD}" \
  -e TZ=Asia/Shanghai \
  -v pgdata:/var/lib/postgresql/data/pgdata \
  postgres:15-alpine \
  postgres -c timezone=Asia/Shanghai
```

等待数据库就绪：

```bash
docker logs -f opencode-db
# 看到 "ready to accept connections" 后按 Ctrl+C 退出
```

#### 3. 启动应用容器

```bash
docker run -d \
  --name opencode-admin \
  --network opencode-net \
  -p "${APP_PORT:-8000}":8000 \
  --security-opt seccomp=unconfined \
  -e ADMIN_USERNAME=admin \
  -e ADMIN_PASSWORD="${ADMIN_PASSWORD}" \
  -e DATABASE_URL="postgresql+psycopg://opencode:${DB_PASSWORD}@opencode-db:5432/opencode" \
  -e TZ=Asia/Shanghai \
  -v ./data:/app/data \
  opencode-admin:1.0.0 \
  python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

#### 4. 验证

```bash
docker ps                    # 检查两个容器 Running
docker logs opencode-admin   # 看到 "Application startup complete"
curl http://localhost:${APP_PORT:-8000}/api/health
```

访问 `http://<服务器IP>:${APP_PORT:-8000}` 即可登录管理端。

## 配置说明

所有配置通过环境变量注入，`.env.example` 已列出全部选项：

| 变量 | 必填 | 说明 |
|---|---|---|
| `ADMIN_USERNAME` | 是 | 管理员账号，仅首次启动创建时生效 |
| `ADMIN_PASSWORD` | 是 | 管理员密码，仅首次启动创建时生效 |
| `PG_PASSWORD` | 是 | PostgreSQL 密码，建议仅使用字母数字 |
| `PG_DB` / `PG_USER` / `PG_VERSION` | 否 | 数据库名/用户/镜像版本，默认 `opencode` / `opencode` / `15` |
| `APP_PORT` | 否 | 宿主机映射端口，默认 `8000` |
| `JWT_SECRET` | 否 | 留空则自动生成并持久化到 `data/.jwt_secret` |
| `TZ` | 否 | 容器时区，默认 `Asia/Shanghai` |

初始化后还需在 **系统设置** 中配置：

1. **供应商**：地址（如 `http://10.0.0.5:8000/v1`）、API Key、权重、该供应商支持的模型列表
2. **全局并发上限**：整个网关同时进行的请求数，0 表示不限制
3. **对外网关地址**：员工电脑可达的地址（多网卡或域名场景必填）
4. **配置下发**：系统提示词、Skills、MCP

## 员工使用流程

1. 管理员在 **用户管理** 创建账号（如五位数字工号），告知初始密码
2. 员工登录 → **OpenCode软件下载** → 下载一键安装并纳管脚本
3. 双击运行脚本，自动完成：下载安装包 → 注册设备 → 写入网关配置与提示词/Skills/MCP → 静默安装 → 校验 → 启动
4. 在桌面端模型选择器中选择 `IWK 内网大模型` 即可使用

## 项目结构

```
OpenCoder/
├── backend/
│   ├── app/
│   │   ├── main.py              # 应用入口、静态资源托管、启动初始化
│   │   ├── config.py            # 环境变量与默认设置
│   │   ├── models.py            # 数据模型（用户/设备/调用/审计/设置）
│   │   ├── schemas.py           # 请求/响应校验
│   │   ├── security.py          # 密码哈希、JWT、令牌
│   │   ├── audit.py             # 设置读写、供应商解析、审计写入
│   │   ├── gateway/router.py    # OpenAI 兼容网关
│   │   ├── routers/             # auth / overview / devices / calls / desktop / admin
│   │   └── migrate_sqlite_to_pg.py  # 旧版 SQLite 数据迁移脚本
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── views/               # 总览/接入/调用/桌面版/配置下发/审计/用户/设置
│       ├── layouts/             # 管理端布局
│       ├── api/ stores/ router/
├── deploy/离线部署说明.md        # 内网离线部署完整手册
├── tests/                       # 端到端与脚本测试
├── Dockerfile
└── docker-compose.yml
```

## 数据迁移

从旧版本（SQLite 存储）升级到 PostgreSQL：

```bash
# 将旧库放到 data/app.db 后
docker compose up -d db
docker compose run --rm opencode-admin \
  python -m app.migrate_sqlite_to_pg --sqlite /app/data/app.db
docker compose up -d
```

目标库非空时会中止；确认覆盖需追加 `--overwrite`（会清空相关表）。

## 日常运维

| 操作 | Docker Compose | 纯 Docker 模式 |
|---|---|---|
| 启动 / 停止 / 重启 | `docker compose up -d` / `down` / `restart` | `docker start/stop/restart opencode-admin opencode-db` |
| 查看日志 | `docker compose logs -f --tail=200` | `docker logs -f opencode-admin` |
| 数据备份 | `docker compose exec db pg_dump ...` | `docker exec -it opencode-db pg_dump -U opencode opencode > backup.sql` |
| 重置管理员密码 | `docker exec -it opencode-admin python ...` | 同上（容器名不变，命令通用） |
| 版本升级 | 重新 build → `docker compose up -d` | 重新 build → 停止旧容器 → 删除旧容器 → 重新启动 |

## 常见问题

| 问题 | 处理 |
|---|---|
| 桌面端模型列表为空 | 系统设置中未配置供应商或模型；配置后重新运行一键脚本 |
| 网关返回 404 `model_not_found` | 请求的模型未在任何启用的供应商中声明 |
| 网关返回 429 | 触发 Token 配额或并发上限；在用户管理/系统设置中调大或改为 0 |
| 网关返回 502 | 上游不可达；检查供应商地址与密钥，可用「测试连接」验证 |
| 提示「一台电脑」无法接入 | 每个账号仅允许一台设备；先在接入情况中删除旧设备 |
| 修改提示词/Skills/MCP 后未更新 | 提示词对网关立即生效；Skills/MCP 由客户端每 10 分钟同步，可重新登录触发 |

## 许可

本项目为企业内部使用项目，未经授权请勿对外分发。

---

<div align="center">

**[English Documentation →](README.en.md)**

</div>
