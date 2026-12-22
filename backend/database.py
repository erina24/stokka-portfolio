"""DB への接続(SQLAlchemy の engine とセッション)。

DATABASE_URL は環境変数からだけ読む(docker compose では compose.yaml が入れる)。パスワードはコードに書かない。
compose.yaml と同じ `postgresql://...` の形で受け取り、
SQLAlchemy が psycopg(v3)を使うように `postgresql+psycopg://...` に変える。
"""

import os
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("環境変数 DATABASE_URL がありません。docker compose で動かすか、DATABASE_URL を入れてください")
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


engine = create_engine(get_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI の Depends で使うセッション。リクエストが終わったら閉じる。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
