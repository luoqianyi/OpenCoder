from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATA_DIR, DATABASE_URL


def _build_engine():
    if DATABASE_URL:
        # 生产：PostgreSQL（如 postgresql+psycopg://user:pass@db:5432/opencode）
        return create_engine(DATABASE_URL, pool_pre_ping=True,
                             pool_size=10, max_overflow=20, pool_recycle=1800)
    # 本地开发/测试回退：SQLite
    return create_engine(
        f"sqlite:///{DATA_DIR / 'app.db'}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )


engine = _build_engine()


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _):
    if engine.dialect.name != "sqlite":
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass
