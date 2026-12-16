import json

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import audit, available_models, config_version, get_settings
from ..deps import get_client_ip, get_current_user, get_db
from ..models import ApiCall, Device, User
from ..schemas import DeviceRegisterIn
from ..security import create_reg_token, decode_token, sha256_hex
from .overview import _online_threshold_minutes, device_online

router = APIRouter(prefix="/api/devices", tags=["devices"])

INSTALL_MODE_ORDER = ("desktop", "vscode", "idea")
INSTALL_MODE_LABELS = {"desktop": "桌面版", "vscode": "VS Code 插件版",
                       "idea": "IDEA 插件版"}


def parse_install_modes(raw: str | None) -> list[str]:
    """逗号分隔的安装方式 -> 去重并保持固定顺序的列表。"""
    values = {m.strip() for m in (raw or "").split(",") if m.strip()}
    return [m for m in INSTALL_MODE_ORDER if m in values]


def merge_install_modes(raw: str | None, mode: str) -> str:
    """在已有安装方式上追加一种（用于累计桌面版/VS Code/IDEA 多端安装）。"""
    values = set(parse_install_modes(raw))
    values.add(mode)
    return ",".join([m for m in INSTALL_MODE_ORDER if m in values])


@router.get("")
def list_devices(keyword: str = "", user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    threshold = _online_threshold_minutes(db)
    q = db.query(Device, User.username).join(User, Device.user_id == User.id)
    if user.role != "admin":
        q = q.filter(Device.user_id == user.id)
    kw = keyword.strip()
    if kw:
        like = f"%{kw}%"
        q = q.filter((Device.hostname.like(like)) | (Device.ip.like(like)) | (User.username.like(like)))
    rows = q.order_by(Device.last_active_at.desc().nullslast(), Device.registered_at.desc()).all()
    items = []
    for d, username in rows:
        items.append({
            "id": d.id,
            "username": username,
            "hostname": d.hostname,
            "ip": d.ip,
            "status": d.status,
            "install_modes": parse_install_modes(d.install_modes),
            "online": d.status == "active" and device_online(d.last_active_at, threshold),
            "registered_at": d.registered_at,
            "last_active_at": d.last_active_at,
        })
    return {"items": items}


@router.delete("/{device_id}")
def delete_device(device_id: int, request: Request,
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = db.get(Device, device_id)
    if not d:
        raise HTTPException(status_code=404, detail="设备不存在")
    if user.role != "admin" and d.user_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作他人设备")
    owner = db.get(User, d.user_id)
    hostname, ip = d.hostname, d.ip
    # 先解除调用记录对设备的引用，保留历史调用明细，避免外键约束导致删除失败
    db.query(ApiCall).filter(ApiCall.device_id == d.id).update(
        {ApiCall.device_id: None}, synchronize_session=False)
    db.delete(d)
    db.commit()
    audit(db, user=user, action="DEVICE_DELETE",
          detail=f"删除设备 {hostname}（{ip}，工号 {owner.username if owner else d.user_id}）",
          ip=get_client_ip(request))
    return {"ok": True}


def _forwarded_base(request: Request) -> str:
    """按反向代理头还原客户端实际访问的协议与主机（Cloudflare/Nginx 终止 HTTPS 时必需）。"""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
    proto = proto.split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host")
            or request.url.netloc)
    host = host.split(",")[0].strip()
    return f"{proto}://{host}".rstrip("/")


def _gateway_url(request: Request, db: Session) -> str:
    configured = (get_settings(db).get("gateway_public_url") or "").replace("`", "").strip()
    configured = configured.strip("'\"").rstrip("/")
    base = _forwarded_base(request)
    if configured.startswith(("http://", "https://")):
        # 经 HTTPS 反代访问时，若配置的是同主机的 http 地址，自动升级为 https，
        # 否则客户端会先收到 301，跟随跳转时 POST 变成 GET，最终在网关上 404
        if configured.startswith("http://") and base.startswith("https://"):
            cp, bp = urlparse(configured), urlparse(base)
            if cp.netloc == bp.netloc:
                return "https://" + cp.netloc + (cp.path or "")
        return configured
    return base


@router.post("/unregister")
def unregister_device(request: Request, db: Session = Depends(get_db)):
    """客户端卸载时自动注销自身设备记录（设备令牌鉴权，仅能删除自己）。"""
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    d = None
    if token:
        d = db.query(Device).filter(Device.token_hash == sha256_hex(token),
                                    Device.status == "active").first()
    if not d:
        raise HTTPException(status_code=401, detail="设备令牌无效")
    owner = db.get(User, d.user_id)
    hostname, ip = d.hostname, d.ip
    # 先解除调用记录对设备的引用，保留历史调用明细，避免外键约束导致注销失败
    db.query(ApiCall).filter(ApiCall.device_id == d.id).update(
        {ApiCall.device_id: None}, synchronize_session=False)
    db.delete(d)
    db.commit()
    audit(db, username=owner.username if owner else "", action="DEVICE_UNREGISTER",
          detail=f"客户端卸载自动注销设备：{hostname}（{ip}）", ip=get_client_ip(request))
    return {"ok": True}


@router.post("/register")
def register_device(body: DeviceRegisterIn, request: Request, db: Session = Depends(get_db)):
    """设备接入注册：由一键配置脚本调用，使用注册码鉴权（非会话）。"""
    payload = decode_token(body.reg_token)
    if not payload or payload.get("purpose") != "device_register":
        raise HTTPException(status_code=401, detail="注册码无效或已过期，请重新下载配置脚本")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        raise HTTPException(status_code=403, detail="账号不可用")

    import secrets
    device_token = "dev-" + secrets.token_urlsafe(32)
    hostname = (body.hostname or "").strip()[:256]
    ip = (body.ip or "").strip() or get_client_ip(request)
    install_mode = body.install_mode or "desktop"

    # 单设备限制：一个账号只允许在一台电脑（IP）上安装使用；
    # 同一主机名换 IP（DHCP 变化）视为同一台机器，允许并更新。
    existing = db.query(Device).filter(Device.user_id == user.id,
                                       Device.status == "active").all()
    if existing:
        same_ip = bool(ip) and any((d.ip or "").strip() == ip for d in existing)
        same_host = bool(hostname) and any((d.hostname or "") == hostname for d in existing)
        if not (same_ip or same_host):
            ips = "、".join(sorted({(d.ip or "").strip() for d in existing
                                    if (d.ip or "").strip()})) or "未知"
            audit(db, user=user, action="DEVICE_REGISTER_DENIED",
                  detail=f"拒绝在多台电脑安装：已有设备 IP {ips}，本次主机 "
                         f"{hostname or '-'}（IP {ip or '-'}）",
                  ip=get_client_ip(request))
            raise HTTPException(
                status_code=409,
                detail=f"该工号已在 IP {ips} 的电脑上安装 OpenCode 桌面版，"
                       f"一个账号仅允许在一台电脑使用。如需更换电脑，请先在原电脑运行"
                       f"「一键卸载脚本」，或联系管理员删除原设备记录后再安装。",
            )

    # 同一用户同一主机名视为同一台设备：轮换令牌、更新信息
    d = db.query(Device).filter(Device.user_id == user.id, Device.hostname == hostname).first()
    if d:
        d.token_hash = sha256_hex(device_token)
        d.ip = ip
        d.status = "active"
        d.install_modes = merge_install_modes(d.install_modes, install_mode)
    else:
        d = Device(user_id=user.id, token_hash=sha256_hex(device_token),
                   hostname=hostname, ip=ip, install_modes=install_mode)
        db.add(d)
    db.commit()
    db.refresh(d)

    mode_label = INSTALL_MODE_LABELS.get(install_mode, install_mode)
    audit(db, user=user, action="DEVICE_REGISTER",
          detail=f"设备接入：{hostname}（{ip}，{mode_label}）", ip=get_client_ip(request))

    settings = get_settings(db)
    gw = _gateway_url(request, db)
    client_models = available_models(settings)
    # 下发完整模型对象（能力字段原样写入客户端 opencode.json），键即模型 ID；
    # x_gateway 是网关侧采样覆盖，不下发
    models = {m["id"]: {k: v for k, v in m.items() if k not in ("id", "x_gateway")}
              for m in client_models}
    provider = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "IWK 内网大模型",
        "options": {
            "baseURL": f"{gw}/gateway/v1",
            "apiKey": device_token,
        },
        "models": models,
    }
    config = {"provider": {"iwk": provider}}
    if models:
        config["model"] = f"iwk/{client_models[0]['id']}"

    payload = {
        "device_token": device_token,
        "gateway_url": f"{gw}/gateway/v1",
        "config": config,
        "models": client_models,
        # 配置下发：系统提示词 / Skills / MCP，由安装脚本写入本地配置
        "prompt": settings.get("system_prompt", ""),
        "skills": settings.get("skills", []),
        "mcps": settings.get("mcps", []),
        "config_version": config_version(settings),
    }
    # 显式 charset，确保 PowerShell 5.1 Invoke-RestMethod 正确解码中文
    from fastapi.responses import Response as _Resp
    return _Resp(content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                 media_type="application/json; charset=utf-8")
