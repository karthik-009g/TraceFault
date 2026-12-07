"""Explicit PostgreSQL sessions; callers own transaction boundaries."""
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


def make_engine(url: str):
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise ValueError("TraceFault persistence requires PostgreSQL")
    return create_engine(parsed, pool_pre_ping=True)


def make_sessions(url: str):
    return sessionmaker(bind=make_engine(url), expire_on_commit=False)
