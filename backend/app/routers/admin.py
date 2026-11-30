import secrets
import string
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..audit import (audit, available_models, enabled_upstreams, get_settings,
                     save_settings)
from ..deps import get_client_ip, get_db, require_admin
from ..models import ApiCall, AuditLog, User
from ..schemas import (ModelProbeIn, RegisterIn, SettingsIn, UserConcurrencyLimitIn,
                       UserStatusIn, UserTokenLimitIn)
from ..security import hash_password

router = APIRouter(prefix="/api/admin", tags=["admin"],
                   dependencies=[Depends(require_admin)])


# ---------- 用户管理 ----------

@router.get("/users")
def list_users(keyword: str = "", db: Session = Depends(get_db)):
    q = db.query(User)
    kw = keyword.strip()
    if kw:
        like = f"%{kw}%"
        q = q.filter((User.username.like(like)) | (User.email.like(like)))
    users = q.order_by(User.created_at.desc()).all()
    rows = (db.query(ApiCall.user_id, func.coalesce(func.sum(ApiCall.total_tokens), 0))
              .group_by(ApiCall.user_id).all())
    used = {uid: int(total or 0) for uid, total in rows}
    return {"items": [{
        "id": u.id,
        "username": u.username,
        "email": u.email,
        "iwk_ticket": u.iwk_ticket,
        "role": u.role,
        "status": u.status,
        "token_limit": int(u.token_limit or 0),
        "concurrency_limit": int(u.concurrency_limit or 0),
        "used_tokens": used.get(u.id, 0),
        "created_at": u.created_at,
        "last_login_at": u.last_login_at,
    } for u in users]}


@router.patch("/users/{user_id}/token-limit")
def set_token_limit(user_id: int, body: UserTokenLimitIn, request: Request,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    u.token_limit = body.token_limit
    db.commit()
    audit(db, user=admin, action="USER_TOKEN_LIMIT",
          detail=f"设置用户 {u.username} 的累计 token 上限为 "
                 f"{'不限制' if body.token_limit == 0 else body.token_limit}",
          ip=get_client_ip(request))
    return {"ok": True}


@router.post("/users")
def create_user(body: RegisterIn, request: Request,
                admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """管理员新增用户（替代原公开注册）。"""
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=400, detail="该工号已存在")
    u = User(
        username=body.username,
        password_hash=hash_password(body.password),
        email=body.email,
        iwk_ticket=body.iwk_ticket,
        role="user",
        status="active",
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    audit(db, user=admin, action="USER_CREATE",
          detail=f"新增用户 {u.username}（{u.email}，IWK工单 {u.iwk_ticket}）",
          ip=get_client_ip(request))
    return {"id": u.id, "username": u.username}


@router.patch("/users/{user_id}/concurrency-limit")
def set_concurrency_limit(user_id: int, body: UserConcurrencyLimitIn, request: Request,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    u.concurrency_limit = body.concurrency_limit
    db.commit()
    audit(db, user=admin, action="USER_CONCURRENCY_LIMIT",
          detail=f"设置用户 {u.username} 的并发上限为 "
                 f"{'不限制' if body.concurrency_limit == 0 else body.concurrency_limit}",
          ip=get_client_ip(request))
    return {"ok": True}


@router.patch("/users/{user_id}/status")
def set_user_status(user_id: int, body: UserStatusIn, request: Request,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    if u.id == admin.id:
        raise HTTPException(status_code=400, detail="不能停用自己的账号")
    u.status = body.status
    db.commit()
    audit(db, user=admin, action="USER_STATUS_CHANGE",
          detail=f"{'停用' if body.status == 'disabled' else '启用'}用户 {u.username}",
          ip=get_client_ip(request))
    return {"ok": True}


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, request: Request,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    alphabet = string.ascii_letters + string.digits
    new_pw = "".join(secrets.choice(alphabet) for _ in range(10))
    u.password_hash = hash_password(new_pw)
    db.commit()
    audit(db, user=admin, action="USER_RESET_PASSWORD", detail=f"重置用户 {u.username} 的密码",
          ip=get_client_ip(request))
    return {"new_password": new_pw}


# ---------- 审计日志 ----------

@router.get("/audit-logs")
def audit_logs(start: float | None = None, end: float | None = None,
               action: str = "", username: str = "", page: int = 1, page_size: int = 20,
               db: Session = Depends(get_db)):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    q = db.query(AuditLog)
    if start is not None:
        q = q.filter(AuditLog.created_at >= start)
    if end is not None:
        q = q.filter(AuditLog.created_at <= end)
    if action.strip():
        q = q.filter(AuditLog.action == action.strip())
    if username.strip():
        q = q.filter(AuditLog.username.like(f"%{username.strip()}%"))
    total = q.count()
    rows = (q.order_by(AuditLog.created_at.desc())
             .offset((page - 1) * page_size).limit(page_size).all())
    return {"total": total, "items": [{
        "id": r.id,
        "username": r.username,
        "action": r.action,
        "detail": r.detail,
        "ip": r.ip,
        "created_at": r.created_at,
    } for r in rows], "page": page, "page_size": page_size}


@router.get("/audit-actions")
def audit_actions(db: Session = Depends(get_db)):
    rows = db.query(AuditLog.action).distinct().all()
    return {"items": sorted({r[0] for r in rows})}


# ---------- 系统设置 ----------

@router.get("/settings")
def read_settings(db: Session = Depends(get_db)):
    s = get_settings(db)
    current_models = s.get("models") or []
    # 不回显上游密钥明文，只返回是否已配置
    has_key = bool(s.get("upstream_api_key"))
    s["upstream_api_key"] = ""
    s["upstream_api_key_set"] = has_key
    s["upstreams"] = [
        {**u,
         # 旧配置没有 models 字段时展示为继承全局模型，保存后即固化为供应商自己的列表
         "models": [dict(m) for m in (u.get("models") if u.get("models") is not None
                                      else current_models)],
         "api_key": "", "api_key_set": bool(u.get("api_key"))}
        for u in (s.get("upstreams") or [])
    ]
    # 全局模型列表由启用供应商的模型汇总而来，只读展示
    s["models"] = available_models(s)
    return s


def _derive_models(upstreams: list[dict], fallback: list[dict]) -> list[dict] | None:
    """按供应商模型汇总全局模型；全部供应商都没声明 models 时返回 None（旧配置）。

    已有模型保持原有顺序（默认模型不漂移），新增模型追加在后。
    """
    if not any("models" in u for u in upstreams):
        return None
    out = {}
    for u in upstreams:
        models = u.get("models") if "models" in u else fallback
        for m in models or []:
            out.setdefault(m["id"], {"id": m["id"], "name": m.get("name") or m["id"]})
    ordered, seen = [], set()
    for m in fallback or []:
        mid = str(m.get("id") or "").strip() if isinstance(m, dict) else ""
        if mid in out and mid not in seen:
            ordered.append(out[mid])
            seen.add(mid)
    for mid, m in out.items():
        if mid not in seen:
            ordered.append(m)
    return ordered


@router.put("/settings")
def update_settings(body: SettingsIn, request: Request,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    current = get_settings(db)
    patch = body.model_dump(exclude_unset=True)
    # 密钥留空表示不修改
    if not patch.get("upstream_api_key"):
        patch.pop("upstream_api_key", None)
    if "upstreams" in patch:
        old_keys = {u.get("id"): (u.get("api_key") or "")
                    for u in (current.get("upstreams") or [])}
        patch["upstreams"] = [
            {**u, "api_key": (u.get("api_key") or old_keys.get(u.get("id"), ""))}
            for u in patch["upstreams"]
        ]
        # 供应商自带模型：保存时汇总为全局模型列表（客户端可见/可调用）
        derived = _derive_models(patch["upstreams"], current.get("models") or [])
        if derived is not None:
            patch["models"] = derived
    save_settings(db, {**current, **patch})
    audit(db, user=admin, action="SETTINGS_UPDATE",
          detail="更新系统设置（上游地址/模型/阈值等）", ip=get_client_ip(request))
    return {"ok": True}


@router.post("/gateway-test")
async def gateway_test(request: Request, admin: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    ups = enabled_upstreams(get_settings(db))
    if not ups:
        return {"ok": False, "message": "未配置上游服务地址", "items": []}
    items = []
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        for up in ups:
            headers = {}
            if up["api_key"]:
                headers["authorization"] = f"Bearer {up['api_key']}"
            declared = [m["id"] for m in up.get("models") or []]
            try:
                resp = await client.get(up["base_url"] + "/models", headers=headers)
                if resp.status_code == 200:
                    upstream_ids, count = None, 0
                    try:
                        data = resp.json()
                        rows = data.get("data") if isinstance(data, dict) else None
                        if isinstance(rows, list):
                            count = len(rows)
                            upstream_ids = {str(r.get("id")) for r in rows
                                            if isinstance(r, dict) and r.get("id")}
                        msg = f"连接成功，返回 {count} 个模型"
                    except ValueError:
                        msg = "连接成功"
                    missing = []
                    if declared and upstream_ids is not None:
                        missing = [m for m in declared if m not in upstream_ids]
                        if missing:
                            msg += "；以下声明模型未在上游列表中: " + "、".join(missing)
                        else:
                            msg += "；声明模型均可用"
                    items.append({"name": up["name"], "ok": True, "message": msg,
                                  "models": declared, "missing": missing})
                else:
                    items.append({"name": up["name"], "ok": False,
                                  "message": f"HTTP {resp.status_code}",
                                  "models": declared, "missing": []})
            except httpx.HTTPError as e:
                items.append({"name": up["name"], "ok": False,
                              "message": f"连接失败: {e.__class__.__name__}",
                              "models": declared, "missing": []})
    ok = all(i["ok"] for i in items)
    summary = "；".join(f"{i['name']}: {i['message']}" for i in items)
    return {"ok": ok, "message": summary, "items": items}


@router.post("/upstream-models")
async def probe_upstream_models(body: ModelProbeIn, db: Session = Depends(get_db)):
    """模型探索：按供应商地址请求 /models，返回可选模型列表（保存设置前即可使用）。"""
    base = body.base_url.strip().rstrip("/")
    api_key = body.api_key.strip()
    if not api_key and body.upstream_id:
        for u in get_settings(db).get("upstreams") or []:
            if u.get("id") == body.upstream_id:
                api_key = (u.get("api_key") or "").strip()
                break
    headers = {}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
            resp = await client.get(base + "/models", headers=headers)
    except httpx.HTTPError as e:
        return {"ok": False, "message": f"连接失败: {e.__class__.__name__}", "models": []}
    if resp.status_code != 200:
        return {"ok": False, "message": f"上游返回 HTTP {resp.status_code}", "models": []}
    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "message": "上游返回内容不是合法 JSON", "models": []}
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {"ok": False, "message": "上游未返回标准模型列表（缺少 data 数组）",
                "models": []}
    models, seen = [], set()
    for row in rows:
        if isinstance(row, dict):
            mid = str(row.get("id") or "").strip()
            name = str(row.get("name") or "").strip()
        elif isinstance(row, str):
            mid, name = row.strip(), ""
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append({"id": mid, "name": name or mid})
    return {"ok": True, "message": f"发现 {len(models)} 个模型", "models": models}
