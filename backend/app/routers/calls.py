import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..audit import get_settings
from ..content import unpack_text
from ..deps import get_current_user, get_db
from ..models import ApiCall, User

router = APIRouter(prefix="/api/calls", tags=["calls"])


def cleanup_expired(db: Session) -> int:
    """按保留天数清理过期调用明细；0 表示不清理。返回删除条数。"""
    days = int(get_settings(db).get("call_retention_days") or 0)
    if days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    deleted = (db.query(ApiCall)
                 .filter(ApiCall.created_at < cutoff)
                 .delete(synchronize_session=False))
    db.commit()
    return int(deleted or 0)


def _base_query(user: User, username: str | None, db: Session):
    q = db.query(ApiCall, User.username).join(User, ApiCall.user_id == User.id)
    if user.role != "admin":
        q = q.filter(ApiCall.user_id == user.id)
    elif username and username.strip():
        # 管理员按工号模糊筛选（与前端“可输入模糊匹配”一致）
        q = q.filter(User.username.like(f"%{username.strip()}%"))
    return q


@router.get("")
def list_calls(start: float | None = None, end: float | None = None,
               username: str | None = None, model: str = "", status: str = "",
               keyword: str = "", page: int = 1, page_size: int = 20,
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    q = _base_query(user, username, db)
    if start is not None:
        q = q.filter(ApiCall.created_at >= start)
    if end is not None:
        q = q.filter(ApiCall.created_at <= end)
    if model.strip():
        q = q.filter(ApiCall.model.like(f"%{model.strip()}%"))
    if status in ("success", "failed"):
        q = q.filter(ApiCall.status == status)
    if keyword.strip():
        q = q.filter(ApiCall.request_preview.like(f"%{keyword.strip()}%"))

    total = q.count()
    rows = (q.order_by(ApiCall.created_at.desc())
             .offset((page - 1) * page_size).limit(page_size).all())
    items = []
    for c, uname in rows:
        items.append({
            "id": c.id,
            "username": uname,
            "request_preview": c.request_preview,
            "model": c.model,
            "call_count": 1,  # 每条明细即一次模型调用
            "prompt_tokens": c.prompt_tokens,
            "completion_tokens": c.completion_tokens,
            "total_tokens": c.total_tokens,
            "tokens_estimated": bool(c.tokens_estimated),
            "duration_ms": c.duration_ms,
            "status": c.status,
            "created_at": c.created_at,
        })
    return {"total": total, "items": items, "page": page, "page_size": page_size}


@router.get("/models")
def distinct_models(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = _base_query(user, None, db).with_entities(ApiCall.model).distinct()
    return {"items": sorted({r[0] for r in q.all() if r[0]})}


@router.get("/{call_id}")
def call_detail(call_id: int, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    q = _base_query(user, None, db).filter(ApiCall.id == call_id)
    row = q.first()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    c, uname = row
    return {
        "id": c.id,
        "username": uname,
        "request_preview": c.request_preview,
        "request_content": unpack_text(c.request_content),
        "response_content": unpack_text(c.response_content),
        "model": c.model,
        "call_count": 1,
        "prompt_tokens": c.prompt_tokens,
        "completion_tokens": c.completion_tokens,
        "total_tokens": c.total_tokens,
        "tokens_estimated": bool(c.tokens_estimated),
        "duration_ms": c.duration_ms,
        "status": c.status,
        "error_msg": c.error_msg,
        "created_at": c.created_at,
    }
