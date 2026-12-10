<div align="center">

# OpenCode Admin

**Unified management and metering gateway for OpenCode Desktop in enterprise intranets**

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Vue 3](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vue.js&logoColor=white)](https://vuejs.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/badge/License-Private-lightgrey)](#)

[简体中文](README.md) · [English](README.en.md)

</div>

---

## Overview

OpenCode Admin is a unified management console and metering gateway for the **OpenCode Desktop** client inside an enterprise intranet. Every model request from an employee's desktop client is forwarded through this system to the internal LLM service, with authentication, quota control, usage metering and audit logging applied along the way.

What it solves:

- **Single entry point** — employees never configure upstream URLs or keys; one setup script onboards a machine.
- **Controllable cost** — per-user cumulative token quotas and concurrency limits, enforced at the gateway.
- **Centralized configuration** — system prompt, Skills, MCP servers and model list are maintained by admins and pushed automatically.
- **Full auditability** — each call records request summary, model, token usage and originating device.

## Features

| Area | Capability |
|---|---|
| Model gateway | OpenAI-compatible `/gateway/v1`, weighted routing across providers, automatic failover |
| Provider management | Each provider declares its own model list; requests are routed to providers that declare the model; one-click model discovery |
| Users & quotas | Account management, cumulative token quota, per-user concurrency limit, enable/disable |
| Device onboarding | One-click setup script registers the device; one device per account; tokens revocable |
| Config distribution | System prompt, Skills and MCP maintained centrally; synced at login and every 10 minutes |
| Usage analytics | Dashboard, call details, breakdown by user / model / time |
| Audit log | Logins, settings changes, quota changes and device operations are all recorded |
| Desktop distribution | Built-in installer download and setup-script generation (script valid for 7 days) |

## Tech Stack

- **Backend**: FastAPI + SQLAlchemy 2.0 + PostgreSQL 15, PyJWT auth, httpx forwarding
- **Frontend**: Vue 3 + Element Plus + ECharts + Pinia, built with Vite, fully static with no external dependencies
- **Deployment**: Docker Compose (app + database), supports fully offline deployment

## Architecture

```
Employee machine                              Intranet server
┌─────────────────────┐    model requests   ┌──────────────────────────┐     ┌────────────────┐
│ OpenCode Desktop    │ ──────────────────► │  OpenCode Admin          │ ───► │ Internal LLM   │
│ + opencode.json gw  │                     │  Web UI + metering + audit│ fwd  │ (OpenAI-compat)│
└─────────────────────┘                     └──────────────────────────┘     └────────────────┘
        │                                              ▲
        │ download exe / setup script (registers dev)  │ admin/user browser access
        └──────────────────────────────────────────────┘
```

Request flow:

1. The desktop client calls `POST /gateway/v1/chat/completions` with its device token
2. The gateway validates the device, account status, token quota and concurrency limit
3. It selects providers that declare the requested model and picks one by weight; failures fail over
4. The system prompt is injected when the request carries no system message
5. The request is forwarded upstream, usage and a request summary are recorded, and the response is returned

## Quick Start

### Option 1: Docker Compose (recommended)

```bash
git clone git@github.com:luoqianyi/OpenCoder.git
cd OpenCoder

cp .env.example .env
# Edit .env and at minimum change:
#   ADMIN_PASSWORD=your-admin-password
#   PG_PASSWORD=your-database-password

docker compose up -d --build
docker compose ps          # wait until STATUS shows (healthy)
```

Open `http://<server-ip>:8000` and sign in with the admin account from `.env`.

> `ADMIN_USERNAME` / `ADMIN_PASSWORD` are only used to create the admin account on first start. Change the
> password later from the UI or with
> `docker exec -it opencode-admin python -m app.reset_admin <new-password>`.

### Option 2: Local development

Prerequisites: Python 3.10+, Node.js 20+, and a reachable PostgreSQL 15.

```bash
# Backend
cd backend
pip install -r requirements.txt
export DATA_DIR=../data
export STATIC_DIR=../frontend/dist
export DATABASE_URL=postgresql+psycopg://opencode:password@127.0.0.1:5432/opencode
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD=your-password
python -m uvicorn app.main:app --reload --port 8000

# Frontend (separate terminal)
cd frontend
npm ci
npm run dev          # dev mode, Vite proxies to the backend
# or npm run build   # output in dist/, served by the backend
```

### Option 3: Pure Docker (no compose)

For servers without docker compose installed.

**Prerequisites**: Images imported (`opencode-admin-1.0.0.tar` + `postgres:15-alpine`) and variables set below:

| Variable | Description |
|---|---|
| `DB_PASSWORD` | Database password |
| `ADMIN_PASSWORD` | Admin password |
| `APP_PORT` | Host port, default 8000 |

#### 1. Create the network

```bash
docker network create opencode-net
```

#### 2. Start the database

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

Wait until ready:

```bash
docker logs -f opencode-db
# Ctrl+C when you see "ready to accept connections"
```

#### 3. Start the application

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

#### 4. Verify

```bash
docker ps                    # both containers Running
docker logs opencode-admin   # "Application startup complete"
curl http://localhost:${APP_PORT:-8000}/api/health
```

Open `http://<server-ip>:${APP_PORT:-8000}` in your browser.

## Configuration

All configuration is injected through environment variables; `.env.example` lists every option:

| Variable | Required | Description |
|---|---|---|
| `ADMIN_USERNAME` | Yes | Admin account, used only when the account is first created |
| `ADMIN_PASSWORD` | Yes | Admin password, used only when the account is first created |
| `PG_PASSWORD` | Yes | PostgreSQL password; prefer alphanumeric only |
| `PG_DB` / `PG_USER` / `PG_VERSION` | No | Database / user / image tag, defaults `opencode` / `opencode` / `15` |
| `APP_PORT` | No | Host port mapping, default `8000` |
| `JWT_SECRET` | No | If empty, generated and persisted to `data/.jwt_secret` |
| `TZ` | No | Container timezone, default `Asia/Shanghai` |

After first start, configure the following in **Settings**:

1. **Providers** — base URL (e.g. `http://10.0.0.5:8000/v1`), API key, weight and the models the provider serves
2. **Global concurrency limit** — simultaneous requests across the whole gateway; 0 means unlimited
3. **Public gateway URL** — the address reachable by employee machines (required for multi-NIC or domain setups)
4. **Config distribution** — system prompt, Skills, MCP

## Employee Workflow

1. An admin creates an account under **Users** (e.g. a 5-digit employee ID) and shares the initial password
2. The employee signs in → **OpenCode Desktop** → downloads the one-click setup script
3. Double-clicking the script downloads the installer, registers the device, writes the gateway config plus prompt/Skills/MCP, installs silently, verifies and launches
4. Selecting `IWK Internal LLM` in the desktop model picker is all that's needed

## Project Layout

```
OpenCoder/
├── backend/
│   ├── app/
│   │   ├── main.py              # App entry, static hosting, startup init
│   │   ├── config.py            # Env vars and default settings
│   │   ├── models.py            # Data models (user/device/call/audit/setting)
│   │   ├── schemas.py           # Request/response validation
│   │   ├── security.py          # Password hashing, JWT, tokens
│   │   ├── audit.py             # Settings IO, provider resolution, audit writing
│   │   ├── gateway/router.py    # OpenAI-compatible gateway
│   │   ├── routers/             # auth / overview / devices / calls / desktop / admin
│   │   └── migrate_sqlite_to_pg.py  # Legacy SQLite migration script
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── views/               # Overview/Devices/Calls/Desktop/Distribution/Audit/Users/Settings
│       ├── layouts/             # Admin layout
│       ├── api/ stores/ router/
├── deploy/离线部署说明.md        # Full offline deployment guide (Chinese)
├── tests/                       # End-to-end and script tests
├── Dockerfile
└── docker-compose.yml
```

## Data Migration

Upgrading from an older version that stored data in SQLite:

```bash
# Put the legacy database at data/app.db, then
docker compose up -d db
docker compose run --rm opencode-admin \
  python -m app.migrate_sqlite_to_pg --sqlite /app/data/app.db
docker compose up -d
```

Migration aborts if the target database is not empty; add `--overwrite` to truncate the relevant tables first.

## Operations

| Task | Docker Compose | Pure Docker |
|---|---|---|
| Start / stop / restart | `docker compose up -d` / `down` / `restart` | `docker start/stop/restart opencode-admin opencode-db` |
| View logs | `docker compose logs -f --tail=200` | `docker logs -f opencode-admin` |
| Backup data | `docker compose exec db pg_dump ...` | `docker exec -it opencode-db pg_dump -U opencode opencode > backup.sql` |
| Reset admin password | `docker exec -it opencode-admin python ...` | Same (container name is identical, command works in both) |
| Upgrade | rebuild → `docker compose up -d` | rebuild → stop old container → remove old container → restart |

## FAQ

| Symptom | Resolution |
|---|---|
| Desktop model list is empty | No provider or model configured; configure and re-run the setup script |
| Gateway returns 404 `model_not_found` | The requested model is not declared by any enabled provider |
| Gateway returns 429 | Token quota or concurrency limit hit; raise it or set to 0 |
| Gateway returns 502 | Upstream unreachable; check the provider URL and key with "Test connection" |
| "One computer" onboarding rejected | Each account allows one device; delete the old device first |
| Prompt/Skills/MCP changes not applied | The prompt takes effect immediately at the gateway; Skills/MCP sync every 10 minutes, or re-login to trigger |

## License

Internal enterprise project. Do not redistribute without authorization.

---

<div align="center">

**[中文文档 →](README.md)**

</div>
