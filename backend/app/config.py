import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "app.db"
# 数据库连接串；留空则回退到 SQLite（本地开发/测试），部署时由 compose 注入 PostgreSQL
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
EXE_PATH = DATA_DIR / "opencode-desktop-win-x64.exe"
# OpenCode 命令行（CLI）：桌面端安装包未携带时由管理端单独下发，脚本写入安装目录 resources
CLI_PATH = DATA_DIR / "opencode-cli.exe"
# IDE 插件安装包目录（部署时放入 data/plugins，或通过 PLUGINS_DIR 指定）
PLUGINS_DIR = Path(os.getenv("PLUGINS_DIR", str(DATA_DIR / "plugins")))
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

JWT_SECRET_FILE = DATA_DIR / ".jwt_secret"


def _load_jwt_secret() -> str:
    env = os.getenv("JWT_SECRET")
    if env:
        return env
    if JWT_SECRET_FILE.exists():
        s = JWT_SECRET_FILE.read_text(encoding="utf-8").strip()
        if s:
            return s
    s = secrets.token_hex(32)
    JWT_SECRET_FILE.write_text(s, encoding="utf-8")
    return s


JWT_SECRET = _load_jwt_secret()
JWT_ALG = "HS256"

SESSION_TOKEN_HOURS = 12          # Web 登录令牌有效期
REG_TOKEN_DAYS = 7                # 设备接入注册码有效期

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

# 固定东八区（内网单时区），用于按天/小时聚合
TZ_OFFSET_SQL = "+08:00"

# 请求内容存储上限
PREVIEW_MAX_CHARS = 200           # 列表摘要长度
STORE_MAX_CHARS = 8000            # 明细存储长度（超出截断）

# 设备 last_active_at 节流（秒）
LAST_ACTIVE_THROTTLE = 30

DEFAULT_SETTINGS = {
    "upstream_base_url": "",      # 内网 LLM 服务地址，如 http://10.0.0.5:8000/v1
    "upstream_api_key": "",
    "models": [],                 # [{"id": "deepseek-v3", "name": "DeepSeek V3"}]
    "online_threshold_minutes": 30,
    "gateway_public_url": "",     # 对外网关地址，空则取请求来源推导
    "system_prompt": "",          # 系统提示词，下发为 AGENTS.md
    "skills": [],                 # [{"name","description","content"}]，下发为 skills/<name>/SKILL.md
    "mcps": [],                   # [{"name","config":{...}}]，合并进 opencode.json 的 mcp.servers
    "global_max_concurrency": 0,  # 全局并发上限，0 表示不限制
    # 多上游模型服务：[{"id","name","base_url","api_key","weight","enabled"}]
    # 为空时回退到上面的 upstream_base_url / upstream_api_key 单上游配置
    "upstreams": [],
}


def find_static_dir() -> Path | None:
    """查找前端静态资源目录"""
    env_dir = os.getenv("STATIC_DIR")
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates += [
        Path(__file__).resolve().parent.parent / "static",          # backend/static
        Path(__file__).resolve().parent.parent.parent / "frontend" / "dist",  # 仓库结构
        Path("/app/static"),
        Path("./static"),
    ]
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return None
