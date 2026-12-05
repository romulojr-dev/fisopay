from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from fisopay.config import get_settings

SessionFactory = sessionmaker[Session]


def make_engine(url: str, *, pool_size: int = 10, max_overflow: int = 10) -> Engine:
    return create_engine(url, pool_size=pool_size, max_overflow=max_overflow, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> SessionFactory:
    # expire_on_commit=False: response objects stay readable after the unit of work commits.
    return sessionmaker(bind=engine, expire_on_commit=False)


@lru_cache
def get_engine() -> Engine:
    s = get_settings()
    return make_engine(s.database_url, pool_size=s.db_pool_size, max_overflow=s.db_max_overflow)


@lru_cache
def _default_session_factory() -> SessionFactory:
    return make_session_factory(get_engine())


def get_session_factory() -> SessionFactory:
    """FastAPI dependency. Write endpoints open their own unit of work from the factory."""
    return _default_session_factory()


def get_db() -> Iterator[Session]:
    """FastAPI dependency for read-only endpoints."""
    with _default_session_factory()() as session:
        yield session
