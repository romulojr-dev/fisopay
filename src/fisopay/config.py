from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

StrategyName = Literal["naive", "locking", "serializable", "conditional_update"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FISOPAY_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://fisopay:fisopay@localhost:5432/fisopay"
    transfer_strategy: StrategyName = "locking"
    # Only honored by the naive strategy: sleep between read and write to widen the race.
    naive_race_window_ms: int = 0
    db_pool_size: int = 10
    db_max_overflow: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()
