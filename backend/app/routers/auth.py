import time

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import audit
from ..deps import get_client_ip, get_current_user, get_db
from ..models import User
from ..schemas import ChangePasswordIn, LoginIn
from ..security import create_session_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_out(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "email": u.email,
        "role": u.role,
        "status": u.status,
    }


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == body.username).first()
    ip = get_client_ip(request)
    if not user or not verify_password(body.password, user.password_hash):
        audit(db, username=body.username, action="LOGIN_FAILED",
              detail="登录失败（账号或密码错误）", ip=ip)
        raise HTTPException(status_code=401, detail="账号或密码错误")
    if user.status != "active":
        audit(db, user=user, action="LOGIN_FAILED", detail="登录失败（账号已停用）", ip=ip)
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")
    user.last_login_at = time.time()
    db.commit()
    audit(db, user=user, action="LOGIN", detail="登录成功", ip=ip)
    return {"token": create_session_token(user.id, user.role), "user": user_out(user)}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_out(user)


@router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    user.password_hash = hash_password(body.new_password)
    db.commit()
    audit(db, user=user, action="PASSWORD_CHANGE", detail="修改密码", ip=get_client_ip(request))
    return {"ok": True}
