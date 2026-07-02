from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/queue_db"
    redis_url: str = "redis://localhost:6379/0"
    app_name: str = "Distributed Queue API"
    app_host: str = "0.0.0.0"
    app_port: int = 8000


settings = Settings()
