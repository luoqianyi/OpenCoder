import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import ADMIN_PASSWORD, ADMIN_USERNAME, find_static_dir
from .database import Base, SessionLocal, engine
from .gateway.router import router as gateway_router
from .routers import admin, auth, calls, desktop, devices, overview
from .security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("opencode-admin")


def _ensure_columns() -> None:
    """轻量迁移：为已存在的旧库补充新增列。"""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "users" in tables:
        cols = {c["name"] for c in insp.get_columns("users")}
        for col in ("token_limit", "concurrency_limit"):
            if col in cols:
                continue
            with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    conn.execute(text(
                        f"ALTER TABLE users ADD COLUMN IF NOT EXISTS {col} INTEGER DEFAULT 0"))
                else:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} INTEGER DEFAULT 0"))
            log.info("数据库迁移：users 表已新增 %s 列", col)
    if "devices" in tables:
        cols = {c["name"] for c in insp.get_columns("devices")}
        if "install_modes" not in cols:
            with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    conn.execute(text(
                        "ALTER TABLE devices ADD COLUMN IF NOT EXISTS "
                        "install_modes VARCHAR(64)"))
                else:
                    conn.execute(text(
                        "ALTER TABLE devices ADD COLUMN install_modes VARCHAR(64)"))
                # 历史单值 install_mode 回填为多安装方式；无历史列时默认桌面版
                if "install_mode" in cols:
                    conn.execute(text(
                        "UPDATE devices SET install_modes = "
                        "COALESCE(NULLIF(install_mode, ''), 'desktop') "
                        "WHERE install_modes IS NULL OR install_modes = ''"))
                else:
                    conn.execute(text(
                        "UPDATE devices SET install_modes = 'desktop' "
                        "WHERE install_modes IS NULL OR install_modes = ''"))
            log.info("数据库迁移：devices 表已新增 install_modes 列并回填历史安装方式")
    if "api_calls" in tables:
        cols = {c["name"] for c in insp.get_columns("api_calls")}
        if "response_content" not in cols:
            with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    conn.execute(text("ALTER TABLE api_calls ADD COLUMN IF NOT EXISTS "
                                      "response_content TEXT DEFAULT ''"))
                else:
                    conn.execute(text("ALTER TABLE api_calls ADD COLUMN response_content "
                                      "TEXT DEFAULT ''"))
            log.info("数据库迁移：api_calls 表已新增 response_content 列")


def init_db() -> None:
    Base.metadata.create_all(engine)
    _ensure_columns()
    if not ADMIN_USERNAME or not ADMIN_PASSWORD:
        raise RuntimeError(
            "必须通过环境变量指定管理员账号：ADMIN_USERNAME / ADMIN_PASSWORD"
        )
    db = SessionLocal()
    try:
        from .models import User
        exists = db.query(User).filter(User.username == ADMIN_USERNAME).first()
        if not exists:
            db.add(User(username=ADMIN_USERNAME, password_hash=hash_password(ADMIN_PASSWORD),
                        email="", iwk_ticket="", role="admin", status="active"))
            db.commit()
            log.info("已创建管理员账号 %r（来自环境变量）", ADMIN_USERNAME)
        elif exists.role != "admin":
            exists.role = "admin"
            db.commit()
    finally:
        db.close()


CLEANUP_INTERVAL_SECONDS = 3600  # 调用明细清理周期


async def _cleanup_loop() -> None:
    """后台定时清理过期调用明细（保留天数为 0 时不做任何事）。"""
    while True:
        try:
            db = SessionLocal()
            try:
                deleted = calls.cleanup_expired(db)
            finally:
                db.close()
            if deleted:
                log.info("调用明细清理：删除过期记录 %d 条", deleted)
        except Exception as exc:  # 清理失败不影响服务
            log.warning("调用明细清理失败: %s", exc)
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="OpenCode 管理端", lifespan=lifespan)

app.include_router(auth.router)
app.include_router(overview.router)
app.include_router(devices.router)
app.include_router(calls.router)
app.include_router(desktop.router)
app.include_router(admin.router)
app.include_router(gateway_router)


@app.exception_handler(HTTPException)
async def http_exc_handler(_req, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_exc_handler(_req, exc: RequestValidationError):
    msg = "；".join(e.get("msg", "") for e in exc.errors()) or "参数错误"
    return JSONResponse({"detail": msg}, status_code=422)


@app.get("/api/health", tags=["health"])
def health():
    return {"ok": True, "service": "opencode-admin"}


STATIC_DIR = find_static_dir()
if STATIC_DIR:
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    log.info("前端静态资源目录: %s", STATIC_DIR)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(("api/", "gateway/", "docs", "openapi.json")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (STATIC_DIR / full_path).resolve()
        try:
            candidate.relative_to(STATIC_DIR.resolve())
        except ValueError:
            candidate = STATIC_DIR / "index.html"
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")
else:
    log.warning("未找到前端静态资源目录（仅提供 API 服务）")
