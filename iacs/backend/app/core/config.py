from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="IACS_", extra="ignore")

    database_url: str = "postgresql+psycopg2://iacs:iacs@localhost:5432/iacs"
    # Секрет подписи JWT. В продакшне обязательно задать через переменную окружения.
    jwt_secret: str = "change-me-in-production"
    jwt_ttl_minutes: int = 60 * 12
    # Ключ Fernet (base64, 32 байта) для шифрования API-ключей внешних сервисов.
    fernet_key: str = ""
    storage_dir: Path = Path("./data/files")
    max_upload_mb: int = 50
    ocr_enabled: bool = True
    ocr_languages: str = "rus+uzb+uzb_cyrl+eng"
    # AI (необязательно). Без ключа система работает только на правилах.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-5"
    # Первичный администратор (создаётся при первом запуске, если пользователей нет).
    bootstrap_admin_email: str = "admin@iacs.local"
    bootstrap_admin_password: str = "admin12345"
    cors_origins: str = "http://localhost:5173,http://localhost:8080"
    # Допуск при сравнении сумм (сум), чтобы округления не давали ложных расхождений.
    amount_tolerance: float = 1.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
