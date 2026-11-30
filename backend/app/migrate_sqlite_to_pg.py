"""一次性数据迁移：SQLite -> PostgreSQL。

用法（在容器内执行，应用镜像已包含本脚本）：
    docker compose run --rm opencode-admin \
        python -m app.migrate_sqlite_to_pg --sqlite /app/data/app.db

说明：
- 目标库为空时直接迁移；已有数据默认中止，确认覆盖请加 --overwrite（会清空相关表）。
- 保留原始 id，迁移后重置 PostgreSQL 自增序列。
"""
import argparse
import os
import sys

from sqlalchemy import MetaData, create_engine, select, text

from .config import DATA_DIR
from .models import Base

TABLES = ["users", "devices", "api_calls", "audit_logs", "settings"]
CHUNK = 500


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="将 SQLite 数据迁移到 PostgreSQL")
    p.add_argument("--sqlite", default=str(DATA_DIR / "app.db"),
                   help="SQLite 文件路径（默认 /app/data/app.db）")
    p.add_argument("--pg-url", default=os.getenv("DATABASE_URL", ""),
                   help="PostgreSQL 连接串（默认取环境变量 DATABASE_URL）")
    p.add_argument("--overwrite", action="store_true",
                   help="目标表已有数据时先清空（危险）")
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    if not args.pg_url.startswith("postgresql"):
        sys.exit("请通过 --pg-url 或环境变量 DATABASE_URL 提供 PostgreSQL 连接串")
    if not os.path.isfile(args.sqlite):
        sys.exit(f"找不到 SQLite 文件：{args.sqlite}")

    src = create_engine(f"sqlite:///{args.sqlite}")
    dst = create_engine(args.pg_url)
    Base.metadata.create_all(dst)

    src_meta = MetaData()
    src_meta.reflect(bind=src)
    dst_meta = MetaData()
    dst_meta.reflect(bind=dst)

    total = 0
    src_conn = src.connect()
    try:
        with dst.begin() as conn:
            counts = {t: conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
                      for t in TABLES if t in dst_meta.tables}
            if any(counts.values()):
                if not args.overwrite:
                    sys.exit("目标库已有数据，已中止。确认覆盖请加 --overwrite（会清空 "
                             + "、".join(k for k, v in counts.items() if v) + "）")
                for t in reversed(TABLES):
                    if t in dst_meta.tables:
                        conn.execute(text(f'TRUNCATE TABLE "{t}" RESTART IDENTITY CASCADE'))
                print("已清空目标表")

            for name in TABLES:
                if name not in src_meta.tables or name not in dst_meta.tables:
                    continue
                st, dt = src_meta.tables[name], dst_meta.tables[name]
                cols = [c.name for c in st.columns if c.name in dt.columns]
                if not cols:
                    continue
                rows = src_conn.execute(select(*[st.c[c] for c in cols])).mappings().all()
                data = [{c: r[c] for c in cols} for r in rows]
                for i in range(0, len(data), CHUNK):
                    conn.execute(dt.insert(), data[i:i + CHUNK])
                total += len(data)
                print(f"{name}: {len(data)} 行")

            # 重置自增序列，避免后续插入主键冲突
            for name in TABLES:
                if name in dst_meta.tables and "id" in dst_meta.tables[name].c:
                    conn.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM \"{name}\"), 1), "
                        f"(SELECT COUNT(*) > 0 FROM \"{name}\"))"))
    finally:
        src_conn.close()
        src.dispose()
        dst.dispose()

    print(f"迁移完成，共 {total} 行")


if __name__ == "__main__":
    main()
