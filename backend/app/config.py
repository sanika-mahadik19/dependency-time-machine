from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Dependency Time Machine API"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://dtm:dtm_dev_password@localhost:5432/dtm"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    repo_storage_root: Path = Path("./data/repos")
    sandbox_worktree_root: Path = Path("./data/worktrees")
    local_repository_roots: list[Path] = Field(default_factory=list)
    resolution_target_platform: Literal["linux", "windows", "macos"] = "linux"
    sandbox_image: str = "dtm-python-sandbox:0.1.0"
    sandbox_timeout_seconds: int = 300
    sandbox_memory_limit: str = "1536m"
    sandbox_cpu_limit: float = 1.5
    sandbox_pids_limit: int = 128
    sandbox_egress_proxy_url: str = "http://egress-proxy:8888"

    llm_provider: str = "none"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str = Field(default="", repr=False)
    openai_api_key: str = Field(default="", repr=False)
    openai_chat_model: str = "gpt-4o-mini"
    groq_api_key: str = Field(default="", repr=False)
    groq_chat_model: str = "llama-3.3-70b-versatile"
    hf_token: str = Field(default="", repr=False)
    hf_chat_model: str = "meta-llama/Llama-3.1-8B-Instruct"
    llm_timeout_seconds: int = 30
    chatbot_rate_limit_per_minute: int = 20
    chatbot_context_window_messages: int = 16
    chatbot_max_tool_rounds: int = 5

    github_app_id: str = ""
    github_webhook_secret: str = ""
    github_private_key_path: str = ""
    github_token: str = Field(default="", repr=False)
    approval_reviewer_allowlist: list[str] = Field(
        default_factory=lambda: ["local-reviewer"]
    )
    session_cookie_name: str = "dtm_session"
    session_ttl_hours: int = 72
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    def model_post_init(self, __context: object) -> None:
        project_root = Path(__file__).resolve().parents[2]
        for field_name in ("repo_storage_root", "sandbox_worktree_root"):
            path = getattr(self, field_name)
            if not path.is_absolute():
                setattr(self, field_name, (project_root / path).resolve())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
