"""OpenAI 兼容网关：桌面端模型请求经此转发到内网 LLM 服务并计量记录。"""
import asyncio
import json
import logging
import random
import time

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..audit import available_models, enabled_upstreams, get_settings
from ..config import LAST_ACTIVE_THROTTLE, PREVIEW_MAX_CHARS, STORE_MAX_CHARS
from ..database import SessionLocal
from ..deps import get_db
from ..models import ApiCall, Device, User
from ..security import sha256_hex

router = APIRouter(prefix="/gateway/v1", tags=["gateway"])
log = logging.getLogger("opencode-admin.gateway")

_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10, read=600, write=120, pool=30),
    limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
    trust_env=False,  # 内网直连上游，不使用系统代理
)

_last_active_cache: dict[int, float] = {}

# 并发计数（单进程部署；多副本场景需换成 Redis）：全局 + 每用户
_inflight = 0
_user_inflight: dict[int, int] = {}
_inflight_lock = asyncio.Lock()


async def _acquire_slots(user_id: int, global_limit: int, user_limit: int) -> bool:
    global _inflight
    async with _inflight_lock:
        if global_limit > 0 and _inflight >= global_limit:
            return False
        current = _user_inflight.get(user_id, 0)
        if user_limit > 0 and current >= user_limit:
            return False
        _inflight += 1
        _user_inflight[user_id] = current + 1
        return True


async def _release_slots(user_id: int) -> None:
    global _inflight
    async with _inflight_lock:
        if _inflight > 0:
            _inflight -= 1
        current = _user_inflight.get(user_id, 0)
        if current <= 1:
            _user_inflight.pop(user_id, None)
        else:
            _user_inflight[user_id] = current - 1


def _candidates(ups: list[dict]) -> list[dict]:
    """加权随机选第一个，其余按权重降序作为故障转移顺序。"""
    pool = []
    for u in ups:
        pool.extend([u] * max(1, int(u.get("weight") or 1)))
    first = random.choice(pool)
    rest = sorted([u for u in ups if u["id"] != first["id"]],
                  key=lambda x: -int(x.get("weight") or 1))
    return [first] + rest


def _headers_for(up: dict) -> dict:
    h = {"content-type": "application/json", "accept": "application/json"}
    if up.get("api_key"):
        h["authorization"] = f"Bearer {up['api_key']}"
    return h


def _used_tokens(db: Session, user_id: int) -> int:
    """用户累计已消耗 token（用于总量配额）。"""
    return int(db.query(func.coalesce(func.sum(ApiCall.total_tokens), 0))
                 .filter(ApiCall.user_id == user_id).scalar() or 0)


def _quota_exceeded(user: User, used: int, limit: int) -> Response:
    log.warning("网关配额超限: user=%s used=%s limit=%s", user.username, used, limit)
    body = _openai_error(
        429, f"已超出 token 配额（已用 {used} / 上限 {limit}），请联系管理员调整",
        "insufficient_quota")
    body["error"]["code"] = "insufficient_quota"
    return Response(json.dumps(body, ensure_ascii=False), status_code=429,
                    media_type="application/json")


def _openai_error(status: int, message: str, err_type: str = "invalid_request_error") -> dict:
    return {"error": {"message": message, "type": err_type, "code": None}}


def _extract_text(content) -> str:
    """提取消息文本（content 可能是字符串或分段数组）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                parts.append(str(p.get("text", "")))
        return " ".join(parts)
    return ""


def _build_content(messages: list) -> tuple[str, str]:
    """返回 (列表摘要, 截断存储的完整请求)。"""
    last_user_text = ""
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            last_user_text = _extract_text(m.get("content"))
            break
    preview = " ".join(last_user_text.split())[:PREVIEW_MAX_CHARS]
    try:
        store = json.dumps(messages, ensure_ascii=False)
    except (TypeError, ValueError):
        store = str(messages)
    if len(store) > STORE_MAX_CHARS:
        store = store[:STORE_MAX_CHARS] + "…[已截断]"
    return preview, store


def _estimate_tokens(messages: list, completion_text: str) -> tuple[int, int]:
    """粗略估算（上游未返回 usage 时兜底）：中文约1字符/token，英文约4字符/token，取中2。"""
    try:
        prompt_len = len(json.dumps(messages, ensure_ascii=False))
    except (TypeError, ValueError):
        prompt_len = sum(len(str(m)) for m in messages or [])
    pt = int(prompt_len / 2.5) + 1
    ct = int(len(completion_text or "") / 2.5) + 1
    return pt, ct


def _touch_device(device_id: int) -> None:
    now = time.time()
    if now - _last_active_cache.get(device_id, 0) < LAST_ACTIVE_THROTTLE:
        return
    _last_active_cache[device_id] = now
    db = SessionLocal()
    try:
        d = db.get(Device, device_id)
        if d:
            d.last_active_at = now
            db.commit()
    finally:
        db.close()


def _record_call(*, user_id: int, device_id: int | None, preview: str, content: str,
                 model: str, pt: int, ct: int, estimated: bool, duration_ms: int,
                 status: str, error_msg: str = "") -> None:
    db = SessionLocal()
    try:
        db.add(ApiCall(
            user_id=user_id, device_id=device_id,
            request_preview=preview[:PREVIEW_MAX_CHARS], request_content=content,
            model=model[:128],
            prompt_tokens=pt, completion_tokens=ct, total_tokens=pt + ct,
            tokens_estimated=1 if estimated else 0,
            duration_ms=duration_ms, status=status, error_msg=error_msg[:2000],
        ))
        db.commit()
    finally:
        db.close()


def _auth_device(request: Request, db: Session) -> Device | None:
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        return None
    return db.query(Device).filter(Device.token_hash == sha256_hex(token),
                                   Device.status == "active").first()


@router.get("/models")
def list_models(db: Session = Depends(get_db)):
    settings = get_settings(db)
    data = [{"id": m["id"], "object": "model", "owned_by": "iwk",
             "created": 0} for m in available_models(settings)]
    return {"object": "list", "data": data}


@router.get("/chat/completions")
def chat_completions_get(request: Request):
    """仅支持 POST。GET 常见于 http 地址被 301 到 https 后客户端改写方法，这里给出明确提示。"""
    log.warning("网关收到 GET /chat/completions（应为 POST）ua=%s host=%s xfp=%s",
                request.headers.get("user-agent", "-"), request.headers.get("host", "-"),
                request.headers.get("x-forwarded-proto", "-"))
    body = _openai_error(
        405,
        "该接口仅支持 POST。若管理端地址是 http:// 而实际经 HTTPS 反向代理访问，"
        "301 跳转会把 POST 变成 GET，请把网关地址改为 https:// 后重新运行配置脚本。",
        "invalid_request_error",
    )
    return Response(json.dumps(body, ensure_ascii=False), status_code=405,
                    media_type="application/json", headers={"Allow": "POST"})


@router.post("/chat/completions")
async def chat_completions(request: Request, db: Session = Depends(get_db)):
    device = _auth_device(request, db)
    if not device:
        log.warning("网关鉴权失败: ip=%s ua=%s",
                    request.headers.get("x-forwarded-for", "-"),
                    request.headers.get("user-agent", "-"))
        return Response(json.dumps(_openai_error(401, "无效的 API Key", "authentication_error"),
                                   ensure_ascii=False), status_code=401,
                        media_type="application/json")
    user = db.get(User, device.user_id)
    if not user or user.status != "active":
        return Response(json.dumps(_openai_error(403, "账号已停用", "permission_error"),
                                   ensure_ascii=False), status_code=403,
                        media_type="application/json")

    # 用户累计 token 配额（0 表示不限制）
    token_limit = int(getattr(user, "token_limit", 0) or 0)
    if token_limit > 0:
        used = _used_tokens(db, user.id)
        if used >= token_limit:
            return _quota_exceeded(user, used, token_limit)

    settings = get_settings(db)
    ups = enabled_upstreams(settings)
    if not ups:
        return Response(json.dumps(_openai_error(503, "服务端未配置上游模型服务", "api_error"),
                                   ensure_ascii=False), status_code=503,
                        media_type="application/json")

    raw = await request.body()
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return Response(json.dumps(_openai_error(400, "请求体不是合法 JSON"), ensure_ascii=False),
                        status_code=400, media_type="application/json")

    model = str(payload.get("model") or "")
    if not model:
        return Response(json.dumps(_openai_error(400, "缺少 model 参数"), ensure_ascii=False),
                        status_code=400, media_type="application/json")

    # 模型与供应商绑定：只在声明了该模型的供应商之间分流
    model_ups = [u for u in ups
                 if any(m.get("id") == model for m in u.get("models") or [])]
    if not model_ups:
        log.warning("网关模型无可用上游: user=%s model=%s", user.username, model)
        body = _openai_error(404, f"模型 {model} 未配置可用供应商，请联系管理员",
                             "invalid_request_error")
        body["error"]["code"] = "model_not_found"
        return Response(json.dumps(body, ensure_ascii=False), status_code=404,
                        media_type="application/json")

    stream = bool(payload.get("stream"))
    messages = payload.get("messages") or []

    # 系统提示词动态注入（管理员修改后立即生效，无需客户端重启）
    prompt = (settings.get("system_prompt") or "").strip()
    if prompt and not any(isinstance(m, dict) and m.get("role") == "system" for m in messages):
        messages = [{"role": "system", "content": prompt}] + list(messages)
        payload = {**payload, "messages": messages}
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    preview, content_store = _build_content(messages)

    # 流式请求注入 include_usage 以获取真实 token 用量（上游不支持时回退重试）
    send_body = raw
    if stream and "stream_options" not in payload:
        try:
            p2 = dict(payload)
            p2["stream_options"] = {"include_usage": True}
            send_body = json.dumps(p2, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError):
            send_body = raw

    # 并发限制：全局 + 每用户（0 表示不限制）
    conc_limit = int(settings.get("global_max_concurrency") or 0)
    user_conc = int(getattr(user, "concurrency_limit", 0) or 0)
    if not await _acquire_slots(user.id, conc_limit, user_conc):
        log.warning("网关并发超限: user=%s global=%s user_limit=%s",
                    user.username, conc_limit, user_conc)
        body = _openai_error(429, "并发请求已达上限，请稍后重试", "rate_limit_error")
        body["error"]["code"] = "concurrency_limit"
        return Response(json.dumps(body, ensure_ascii=False), status_code=429,
                        media_type="application/json", headers={"Retry-After": "1"})

    _touch_device(device.id)
    started = time.time()

    async def _send(b: bytes, as_stream: bool, up: dict):
        url = up["base_url"] + "/chat/completions"
        req = _client.build_request("POST", url, content=b, headers=_headers_for(up))
        return await _client.send(req, stream=as_stream)

    # 加权轮询起点 + 故障转移（仅在支持该模型的供应商之间）
    candidates = _candidates(model_ups)
    resp = None
    used = None
    last_err = ""
    for idx, up in enumerate(candidates):
        try:
            r = await _send(send_body, stream, up)
            if stream and r.status_code == 400:
                await r.aclose()
                r = await _send(raw, stream, up)  # 上游不支持 stream_options 时回退
            if r.status_code >= 500 and idx < len(candidates) - 1:
                await r.aclose()
                last_err = f"{up['name']} HTTP {r.status_code}"
                log.warning("上游返回 %s，故障转移到下一个: %s", r.status_code, up["name"])
                continue
            resp, used = r, up
            break
        except httpx.HTTPError as e:
            last_err = f"{up['name']} {e.__class__.__name__}"
            log.warning("上游不可用，尝试下一个: %s (%s)", up["name"], e.__class__.__name__)
            continue

    if resp is None:
        duration = int((time.time() - started) * 1000)
        _record_call(user_id=user.id, device_id=device.id, preview=preview,
                     content=content_store, model=model, pt=0, ct=0, estimated=True,
                     duration_ms=duration, status="failed",
                     error_msg=f"所有上游不可用: {last_err}")
        await _release_slots(user.id)
        return Response(json.dumps(_openai_error(502, "所有上游模型服务均不可用", "api_error"),
                                   ensure_ascii=False), status_code=502,
                        media_type="application/json")

    log.info("网关调用: user=%s upstream=%s model=%s stream=%s",
             user.username, used["name"], model, stream)

    # ---- 非流式 ----
    if not stream:
        body = await resp.aread()
        await resp.aclose()
        duration = int((time.time() - started) * 1000)
        if resp.status_code == 200:
            usage, pt, ct, estimated = {}, 0, 0, True
            try:
                data = json.loads(body)
                usage = data.get("usage") or {}
            except (ValueError, UnicodeDecodeError):
                data = {}
            if isinstance(usage, dict) and usage.get("prompt_tokens") is not None:
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("completion_tokens") or 0)
                estimated = False
            else:
                out_text = ""
                try:
                    out_text = _extract_text(data.get("choices", [{}])[0]
                                             .get("message", {}).get("content"))
                except (IndexError, AttributeError, KeyError):
                    pass
                pt, ct = _estimate_tokens(messages, out_text)
            _record_call(user_id=user.id, device_id=device.id, preview=preview,
                         content=content_store, model=model, pt=pt, ct=ct,
                         estimated=estimated, duration_ms=duration, status="success")
        else:
            err = body[:500].decode("utf-8", "ignore")
            _record_call(user_id=user.id, device_id=device.id, preview=preview,
                         content=content_store, model=model, pt=0, ct=0, estimated=True,
                         duration_ms=duration, status="failed",
                         error_msg=f"上游 HTTP {resp.status_code}: {err}")
        await _release_slots(user.id)
        return Response(body, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type", "application/json"))

    # ---- 流式 ----
    if resp.status_code != 200:
        body = await resp.aread()
        await resp.aclose()
        duration = int((time.time() - started) * 1000)
        err = body[:500].decode("utf-8", "ignore")
        _record_call(user_id=user.id, device_id=device.id, preview=preview,
                     content=content_store, model=model, pt=0, ct=0, estimated=True,
                     duration_ms=duration, status="failed",
                     error_msg=f"上游 HTTP {resp.status_code}: {err}")
        await _release_slots(user.id)
        return Response(body, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type", "application/json"))

    user_id, device_id = user.id, device.id

    async def stream_gen():
        usage: dict = {}
        collected_chars = 0
        failed = False
        error_note = ""
        buffer = b""
        try:
            async for chunk in resp.aiter_bytes():
                buffer += chunk
                # 尽力解析 SSE 行，捕获 usage 与输出文本长度
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(data_str)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(obj, dict):
                        u = obj.get("usage")
                        if isinstance(u, dict) and u.get("prompt_tokens") is not None:
                            usage = u
                        try:
                            delta = obj["choices"][0].get("delta", {}).get("content")
                            if delta:
                                collected_chars += len(delta)
                        except (IndexError, KeyError, AttributeError, TypeError):
                            pass
                yield chunk
        except httpx.HTTPError as e:
            failed = True
            error_note = f"流式传输中断: {e.__class__.__name__}"
        finally:
            await resp.aclose()
            await _release_slots(user_id)
            duration = int((time.time() - started) * 1000)
            if failed:
                _record_call(user_id=user_id, device_id=device_id, preview=preview,
                             content=content_store, model=model, pt=0, ct=0,
                             estimated=True, duration_ms=duration, status="failed",
                             error_msg=error_note)
            else:
                if usage:
                    pt = int(usage.get("prompt_tokens") or 0)
                    ct = int(usage.get("completion_tokens") or 0)
                    estimated = False
                else:
                    pt, ct = _estimate_tokens(messages, " " * collected_chars)
                    estimated = True
                _record_call(user_id=user_id, device_id=device_id, preview=preview,
                             content=content_store, model=model, pt=pt, ct=ct,
                             estimated=estimated, duration_ms=duration, status="success")

    media_type = resp.headers.get("content-type", "text/event-stream")
    return StreamingResponse(stream_gen(), status_code=200, media_type=media_type)
