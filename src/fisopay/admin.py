"""Database setup helpers shared by the test suite and the benchmark. Not used by the API."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_SEED_CASH_IN = (
    "INSERT INTO accounts (owner_name, kind) VALUES ('cash_in', 'system') ON CONFLICT DO NOTHING"
)


def ensure_database(url: str) -> None:
    """CREATE DATABASE if it doesn't exist (connects to the 'postgres' maintenance DB)."""
    target = make_url(url)
    admin = create_engine(
        target.set(database="postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True
    )
    try:
        with admin.connect() as conn:
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": target.database}
            )
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    finally:
        admin.dispose()


def migrate(url: str) -> None:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


def reset(engine: Engine) -> None:
    """Empty every table and re-seed cash_in. TRUNCATE doesn't fire the row-level
    immutability trigger: wiping a test database is not the same as editing history."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE idempotency_keys, entries, transactions, accounts "
                "RESTART IDENTITY CASCADE"
            )
        )
        conn.execute(text(_SEED_CASH_IN))
