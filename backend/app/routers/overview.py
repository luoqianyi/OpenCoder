import time

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..audit import get_settings
from ..deps import get_current_user, get_db
from ..models import ApiCall, Device, User

router = APIRouter(prefix="/api/overview", tags=["overview"])


def _scope(query, user: User, username: str | None):
    """管理员可看全部/按工号过滤；普通用户强制只看自己。"""
    if user.role != "admin":
        return query.filter(ApiCall.user_id == user.id)
    if username:
        return query.filter(User.username == username)
    return query


@router.get("/summary")
def summary(start: float | None = None, end: float | None = None, username: str | None = None,
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(ApiCall).join(User, ApiCall.user_id == User.id)
    q = _scope(q, user, username)
    if start is not None:
        q = q.filter(ApiCall.created_at >= start)
    if end is not None:
        q = q.filter(ApiCall.created_at <= end)

    total_calls = q.count()
    failed_calls = q.filter(ApiCall.status == "failed").count()
    total_tokens = q.with_entities(func.coalesce(func.sum(ApiCall.total_tokens), 0)).scalar() or 0

    # 接入账号：已注册设备的去重用户数（不受时间过滤影响）
    dq = db.query(Device.user_id).distinct()
    if user.role != "admin":
        dq = dq.filter(Device.user_id == user.id)
    connected_accounts = dq.count()

    return {
        "total_calls": total_calls,
        "failed_calls": failed_calls,
        "total_tokens": int(total_tokens),
        "connected_accounts": connected_accounts,
    }


@router.get("/chart")
def chart(start: float | None = None, end: float | None = None, username: str | None = None,
          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    now = time.time()
    if end is None:
        end = now
    if start is None:
        # 默认近30天
        start = end - 30 * 86400

    q = db.query(ApiCall).join(User, ApiCall.user_id == User.id)
    q = _scope(q, user, username)
    rows = (q.filter(ApiCall.created_at >= start, ApiCall.created_at <= end)
             .with_entities(ApiCall.created_at, ApiCall.status, ApiCall.total_tokens).all())

    span = end - start
    use_hour = span <= 3 * 86400  # 3天内按小时，否则按天

    # 在 Python 侧分桶（东八区），不依赖 SQLite 的 strftime，兼容 PostgreSQL
    buckets: dict[str, dict] = {}
    for ts, status, tokens in rows:
        if use_hour:
            key = time.strftime("%Y-%m-%d %H:00", time.gmtime(ts + 8 * 3600))
        else:
            key = time.strftime("%Y-%m-%d", time.gmtime(ts + 8 * 3600))
        b = buckets.setdefault(key, {"calls": 0, "failed": 0, "tokens": 0})
        b["calls"] += 1
        if status == "failed":
            b["failed"] += 1
        b["tokens"] += tokens or 0

    # 补全空桶
    series = []
    if use_hour:
        ts = int(start // 3600 * 3600)
        while ts <= end:
            key = time.strftime("%Y-%m-%d %H:00", time.gmtime(ts + 8 * 3600))
            b = buckets.get(key, {"calls": 0, "failed": 0, "tokens": 0})
            series.append({"ts": ts, "label": key[5:], **b})
            ts += 3600
    else:
        ts = int(start // 86400 * 86400)
        while ts <= end:
            key = time.strftime("%Y-%m-%d", time.gmtime(ts + 8 * 3600))
            b = buckets.get(key, {"calls": 0, "failed": 0, "tokens": 0})
            series.append({"ts": ts, "label": key[5:], **b})
            ts += 86400

    return {"series": series, "bucket": "hour" if use_hour else "day"}


@router.get("/users/options")
def user_options(keyword: str = "", user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """供筛选下拉：管理员可模糊搜索全部工号，普通用户仅返回自己。"""
    q = db.query(User.username).filter(User.status == "active")
    if user.role != "admin":
        q = q.filter(User.id == user.id)
    elif keyword.strip():
        q = q.filter(User.username.like(f"%{keyword.strip()}%"))
    usernames = [r[0] for r in q.order_by(User.username).limit(50).all()]
    return {"items": usernames}


def _online_threshold_minutes(db: Session) -> int:
    try:
        return int(get_settings(db).get("online_threshold_minutes", 30))
    except Exception:
        return 30


def device_online(last_active_at: float | None, threshold_minutes: int) -> bool:
    return bool(last_active_at and time.time() - last_active_at <= threshold_minutes * 60)


@router.get("/device-status")
def device_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """快捷接口：当前在线设备数"""
    threshold = _online_threshold_minutes(db)
    q = db.query(Device).filter(Device.status == "active")
    if user.role != "admin":
        q = q.filter(Device.user_id == user.id)
    online = sum(1 for d in q.all() if device_online(d.last_active_at, threshold))
    return {"online_devices": online}
