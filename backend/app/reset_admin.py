"""管理员密码重置工具（忘记密码时使用）。

用法（容器内）：
    docker exec -it opencode-admin python -m app.reset_admin <新密码>
用法（直接运行，在 backend 目录）：
    python -m app.reset_admin <新密码>
"""
import sys

from .config import ADMIN_USERNAME
from .database import Base, SessionLocal, engine
from .models import User
from .security import hash_password


def main() -> None:
    if len(sys.argv) != 2:
        print("用法: python -m app.reset_admin <新密码>")
        sys.exit(1)
    new_password = sys.argv[1]
    if len(new_password) < 6:
        print("密码至少 6 位")
        sys.exit(1)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == ADMIN_USERNAME).first()
        if not user:
            print(f"管理员账号 {ADMIN_USERNAME!r} 不存在（请先设置 ADMIN_USERNAME/ADMIN_PASSWORD 启动服务）")
            sys.exit(1)
        user.password_hash = hash_password(new_password)
        db.commit()
        print(f"管理员 {ADMIN_USERNAME} 的密码已重置")
    finally:
        db.close()


if __name__ == "__main__":
    main()
