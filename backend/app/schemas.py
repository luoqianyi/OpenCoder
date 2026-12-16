import json
import re
from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

USERNAME_RE = re.compile(r"^\d{5}$")
IWK_RE = re.compile(r"^IWKREQ-(\d{8})-(\d{4})$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# opencode 模型能力字段（v1 provider schema）
MODEL_BOOL_FIELDS = ("attachment", "reasoning", "temperature", "tool_call", "interleaved")
MODEL_LIMIT_FIELDS = ("context", "input", "output")
MODEL_MODALITIES = ("text", "audio", "image", "video", "pdf")
MODEL_MAX_BYTES = 16384  # 单个模型配置体积上限，防止原始 JSON 被滥用


def normalize_model(m, *, label: str = "模型") -> dict:
    """归一化单个模型配置：保留 opencode 高级能力字段，未知字段原样透传。

    已知字段做类型校验（布尔 / 非负整数 / 字符串数组 / 对象映射），
    其余字段不解释、不裁剪，作为“原始 JSON”入口下发到客户端 opencode.json。
    """
    if not isinstance(m, dict):
        raise ValueError(f"{label}项必须是对象")
    mid = str(m.get("id", "")).strip()
    if not mid:
        raise ValueError(f"{label}ID不能为空")
    out = {"id": mid, "name": str(m.get("name", "")).strip() or mid}

    for key in MODEL_BOOL_FIELDS:
        if key in m:
            if not isinstance(m[key], bool):
                raise ValueError(f"模型 {mid} 的 {key} 必须是布尔值")
            out[key] = m[key]

    if "limit" in m:
        limit = m["limit"]
        if not isinstance(limit, dict):
            raise ValueError(f"模型 {mid} 的 limit 必须是对象")
        norm = {}
        for key in MODEL_LIMIT_FIELDS:
            if key in limit:
                val = limit[key]
                if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                    raise ValueError(f"模型 {mid} 的 limit.{key} 必须是非负整数")
                norm[key] = val
        out["limit"] = norm

    if "modalities" in m:
        mods = m["modalities"]
        if not isinstance(mods, dict):
            raise ValueError(f"模型 {mid} 的 modalities 必须是对象")
        norm = {}
        for key in ("input", "output"):
            if key in mods:
                vals = mods[key]
                if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                    raise ValueError(f"模型 {mid} 的 modalities.{key} 必须是字符串数组")
                bad = [v for v in vals if v not in MODEL_MODALITIES]
                if bad:
                    raise ValueError(f"模型 {mid} 的 modalities.{key} 只能包含 "
                                     f"{'/'.join(MODEL_MODALITIES)}")
                norm[key] = list(dict.fromkeys(vals))
        out["modalities"] = norm

    if "variants" in m:
        variants = m["variants"]
        if not isinstance(variants, dict) or not all(isinstance(v, dict) for v in variants.values()):
            raise ValueError(f"模型 {mid} 的 variants 必须是「名称 -> 对象」映射")
        out["variants"] = variants

    if "options" in m:
        if not isinstance(m["options"], dict):
            raise ValueError(f"模型 {mid} 的 options 必须是对象")
        out["options"] = m["options"]

    if "headers" in m:
        headers = m["headers"]
        if (not isinstance(headers, dict)
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())):
            raise ValueError(f"模型 {mid} 的 headers 必须是「字符串 -> 字符串」映射")
        out["headers"] = headers

    if "x_gateway" in m:
        out["x_gateway"] = normalize_gateway_sampling(m["x_gateway"], mid)

    for key, value in m.items():
        if key not in ("id", "name") and key not in out:
            out[key] = value

    if len(json.dumps(out, ensure_ascii=False)) > MODEL_MAX_BYTES:
        raise ValueError(f"模型 {mid} 的配置超过 {MODEL_MAX_BYTES} 字节上限")
    return out


# 网关侧采样覆盖：仅管理端与网关使用，不写入客户端 opencode.json
GATEWAY_SAMPLING_FIELDS = (("temperature", 2.0), ("top_p", 1.0))


def normalize_gateway_sampling(gw, mid: str) -> dict:
    """校验模型上的 x_gateway 采样覆盖（网关转发前强制写入请求体）。"""
    if not isinstance(gw, dict):
        raise ValueError(f"模型 {mid} 的 x_gateway 必须是对象")
    norm = {}
    for key, hi in GATEWAY_SAMPLING_FIELDS:
        if key not in gw:
            continue
        val = gw[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"模型 {mid} 的 x_gateway.{key} 必须是数字")
        if not 0 <= val <= hi:
            raise ValueError(f"模型 {mid} 的 x_gateway.{key} 需在 0-{hi:g} 之间")
        norm[key] = float(val)
    return norm


def valid_iwk_ticket(s: str) -> bool:
    m = IWK_RE.fullmatch(s or "")
    if not m:
        return False
    d = datetime.strptime(m.group(1), "%Y%m%d").date()
    return date(2020, 1, 1) <= d <= date.today()


class RegisterIn(BaseModel):
    username: str
    password: str = Field(min_length=6, max_length=64)
    email: str
    iwk_ticket: str

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        if not USERNAME_RE.fullmatch(v):
            raise ValueError("账号必须为五位工号（数字）")
        return v

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        if not EMAIL_RE.fullmatch(v):
            raise ValueError("邮箱格式不正确")
        return v

    @field_validator("iwk_ticket")
    @classmethod
    def check_iwk(cls, v: str) -> str:
        if not valid_iwk_ticket(v):
            raise ValueError("IWK工单号格式应为 IWKREQ-年月日-四位数，例如 IWKREQ-20261120-0008")
        return v


class LoginIn(BaseModel):
    username: str
    password: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=64)


class DeviceRegisterIn(BaseModel):
    reg_token: str
    hostname: str = Field(default="", max_length=256)
    ip: str = Field(default="", max_length=64)
    install_mode: str = "desktop"

    @field_validator("install_mode")
    @classmethod
    def check_install_mode(cls, v: str) -> str:
        v = (v or "desktop").strip().lower()
        if v not in ("desktop", "vscode", "idea"):
            raise ValueError("安装方式必须为 desktop / vscode / idea")
        return v


class ConfigReportIn(BaseModel):
    """客户端上报 opencode.json 被本地修改。"""
    config_hash: str = Field(default="", max_length=128)
    changed_keys: list[str] = []

    @field_validator("changed_keys")
    @classmethod
    def check_changed_keys(cls, v: list[str]) -> list[str]:
        return [str(k).strip()[:64] for k in (v or [])[:20] if str(k).strip()]


NAME_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class SettingsIn(BaseModel):
    upstream_base_url: str = ""
    upstream_api_key: str = ""
    models: list[dict] = []
    online_threshold_minutes: int = 30
    gateway_public_url: str = ""
    system_prompt: str = Field(default="", max_length=20000)
    skills: list[dict] = []
    mcps: list[dict] = []
    global_max_concurrency: int = Field(default=0, ge=0, le=1000)
    call_retention_days: int = Field(default=0, ge=0, le=3650)
    upstreams: list[dict] = []

    @field_validator("upstream_base_url", "gateway_public_url")
    @classmethod
    def check_url(cls, v: str) -> str:
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("地址必须以 http:// 或 https:// 开头")
        return v.rstrip("/")

    @field_validator("online_threshold_minutes")
    @classmethod
    def check_threshold(cls, v: int) -> int:
        if not 1 <= v <= 1440:
            raise ValueError("在线判定阈值需在 1-1440 分钟之间")
        return v

    @field_validator("skills")
    @classmethod
    def check_skills(cls, v: list[dict]) -> list[dict]:
        result, seen = [], set()
        for s in v:
            name = str(s.get("name", "")).strip()
            if not NAME_SLUG_RE.fullmatch(name):
                raise ValueError("Skill 名称只能包含字母、数字、下划线和短横线（1-40 字符）")
            if name in seen:
                raise ValueError(f"Skill 名称重复：{name}")
            seen.add(name)
            result.append({
                "name": name,
                "description": str(s.get("description", "")).strip()[:200],
                "content": str(s.get("content", ""))[:20000],
            })
        return result

    @field_validator("mcps")
    @classmethod
    def check_mcps(cls, v: list[dict]) -> list[dict]:
        result, seen = [], set()
        for m in v:
            name = str(m.get("name", "")).strip()
            if not NAME_SLUG_RE.fullmatch(name):
                raise ValueError("MCP 名称只能包含字母、数字、下划线和短横线（1-40 字符）")
            if name in seen:
                raise ValueError(f"MCP 名称重复：{name}")
            seen.add(name)
            cfg = m.get("config")
            if not isinstance(cfg, dict) or not cfg:
                raise ValueError(f"MCP {name} 的配置必须是非空 JSON 对象")
            result.append({"name": name, "config": cfg})
        return result

    @field_validator("upstreams")
    @classmethod
    def check_upstreams(cls, v: list[dict]) -> list[dict]:
        result, seen = [], set()
        for u in v:
            uid = str(u.get("id", "")).strip()
            if not NAME_SLUG_RE.fullmatch(uid):
                raise ValueError("供应商 ID 只能包含字母、数字、下划线和短横线（1-40 字符）")
            if uid in seen:
                raise ValueError(f"供应商 ID 重复：{uid}")
            seen.add(uid)
            base = str(u.get("base_url", "")).strip().rstrip("/")
            if not base.startswith(("http://", "https://")):
                raise ValueError(f"供应商 {uid} 的地址必须以 http:// 或 https:// 开头")
            weight = int(u.get("weight") or 1)
            if not 1 <= weight <= 100:
                raise ValueError(f"供应商 {uid} 的权重需在 1-100 之间")
            item = {
                "id": uid,
                "name": str(u.get("name", "")).strip() or uid,
                "base_url": base,
                "api_key": str(u.get("api_key", "")),
                "weight": weight,
                "enabled": bool(u.get("enabled", True)),
            }
            # 供应商自带模型列表；不传该字段视为旧配置，运行时继承全局模型列表
            if "models" in u:
                raw = u.get("models")
                if not isinstance(raw, list):
                    raise ValueError(f"供应商 {uid} 的模型列表必须是数组")
                models, mseen = [], set()
                for m in raw:
                    norm = normalize_model(m, label=f"供应商 {uid} 的模型")
                    if norm["id"] in mseen:
                        raise ValueError(f"供应商 {uid} 的模型ID重复：{norm['id']}")
                    mseen.add(norm["id"])
                    models.append(norm)
                item["models"] = models
            result.append(item)
        return result

    @field_validator("models")
    @classmethod
    def check_models(cls, v: list[dict]) -> list[dict]:
        result, seen = [], set()
        for m in v:
            norm = normalize_model(m)
            if norm["id"] in seen:
                raise ValueError(f"模型ID重复：{norm['id']}")
            seen.add(norm["id"])
            result.append(norm)
        return result


class UserStatusIn(BaseModel):
    status: str = Field(pattern="^(active|disabled)$")


class AdminSetPasswordIn(BaseModel):
    """管理员修改指定用户的登录密码。"""
    new_password: str = Field(min_length=6, max_length=64)


class UserTokenLimitIn(BaseModel):
    token_limit: int = Field(default=0, ge=0)  # 0 表示不限制


class ModelProbeIn(BaseModel):
    """模型探索：按供应商地址拉取可用模型，api_key 留空时可复用已保存供应商的密钥。"""
    base_url: str
    api_key: str = ""
    upstream_id: str = ""

    @field_validator("base_url")
    @classmethod
    def check_probe_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not v.startswith(("http://", "https://")):
            raise ValueError("地址必须以 http:// 或 https:// 开头")
        return v


class UserConcurrencyLimitIn(BaseModel):
    concurrency_limit: int = Field(default=0, ge=0, le=100)  # 0 表示不限制
