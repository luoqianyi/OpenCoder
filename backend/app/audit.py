
"""审计日志与系统设置工具。"""
import json

from sqlalchemy.orm import Session

from .config import DEFAULT_SETTINGS
from .models import AuditLog, Setting, User
from .schemas import normalize_model


def audit(db: Session, *, user: User | None = None, username: str | None = None,
          action: str, detail: str = "", ip: str = "") -> None:
    log = AuditLog(
        user_id=user.id if user else None,
        username=username or (user.username if user else ""),
        action=action,
        detail=detail,
        ip=ip,
    )
    db.add(log)
    db.commit()


def get_settings(db: Session) -> dict:
    result = dict(DEFAULT_SETTINGS)
    for row in db.query(Setting).all():
        if row.key in result:
            try:
                result[row.key] = json.loads(row.value)
            except (ValueError, TypeError):
                result[row.key] = row.value
    return result


def _norm_models(models) -> list[dict]:
    """归一化模型列表（保留能力字段），忽略空项；非法项退化为仅 id/name。"""
    out = []
    for m in models or []:
        if isinstance(m, dict):
            try:
                out.append(normalize_model(m))
            except ValueError:
                mid = str(m.get("id") or "").strip()
                if mid:
                    out.append({"id": mid, "name": str(m.get("name") or "").strip() or mid})
        elif isinstance(m, str) and m.strip():
            out.append({"id": m.strip(), "name": m.strip()})
    return out


def enabled_upstreams(settings: dict) -> list[dict]:
    """启用的供应商列表；每个供应商携带自己声明的模型。

    未配置多供应商时回退到旧版单上游字段，此时模型取全局列表。
    """
    default_models = _norm_models(settings.get("models"))
    raw = settings.get("upstreams") or []
    ups = []
    for u in raw:
        base = (u.get("base_url") or "").strip().rstrip("/")
        if not base or not u.get("enabled", True):
            continue
        # 旧配置没有 models 字段时，视为该供应商支持全部全局模型
        models = default_models if u.get("models") is None else _norm_models(u.get("models"))
        ups.append({
            "id": u.get("id") or "upstream",
            "name": u.get("name") or u.get("id") or "供应商",
            "base_url": base,
            "api_key": u.get("api_key") or "",
            "weight": max(1, int(u.get("weight") or 1)),
            "models": models,
        })
    if raw:
        # 已显式配置供应商时，全部停用就表示没有可用上游，不再回退旧字段
        return ups
    legacy = (settings.get("upstream_base_url") or "").strip()
    if legacy:
        return [{"id": "default", "name": "默认上游", "base_url": legacy.rstrip("/"),
                 "api_key": settings.get("upstream_api_key") or "", "weight": 1,
                 "models": default_models}]
    return []


def available_models(settings: dict) -> list[dict]:
    """客户端可见模型：启用供应商所声明模型的并集（按 id 去重）。

    顺序优先沿用已保存的全局模型列表，保证默认模型（列表第一项）不因供应商顺序变化而漂移。
    """
    ups = enabled_upstreams(settings)
    if not ups:
        if settings.get("upstreams"):
            return []
        return _norm_models(settings.get("models"))
    out = {}
    for u in ups:
        for m in u.get("models") or []:
            out.setdefault(m["id"], m)
    ordered, seen = [], set()
    for m in _norm_models(settings.get("models")):
        if m["id"] in out and m["id"] not in seen:
            ordered.append(out[m["id"]])
            seen.add(m["id"])
    for mid, m in out.items():
        if mid not in seen:
            ordered.append(m)
    return ordered


def config_version(settings: dict) -> str:
    """客户端配置版本：模型/提示词/Skills/MCP 变化时改变。

    x_gateway 是网关侧采样覆盖，不影响客户端配置，不参与版本号计算。
    """
    import hashlib

    payload = {
        "models": sorted(({k: v for k, v in m.items() if k != "x_gateway"}
                          for m in available_models(settings)), key=lambda m: m["id"]),
        "prompt": settings.get("system_prompt") or "",
        "skills": settings.get("skills") or [],
        "mcps": settings.get("mcps") or [],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def save_settings(db: Session, data: dict) -> None:
    for key, value in data.items():
        if key not in DEFAULT_SETTINGS:
            continue
        row = db.get(Setting, key)
        stored = json.dumps(value, ensure_ascii=False)
        if row:
            row.value = stored
        else:
            db.add(Setting(key=key, value=stored))
    db.commit()
