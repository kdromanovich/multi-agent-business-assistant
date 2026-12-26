from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


_PUBLIC_KEYS = {"change-me", "demo-submitter", "demo-reviewer"}


class Settings(BaseSettings):
    app_name: str = "Multi-Agent Business Assistant"
    api_key: str = Field(default="change-me", repr=False, exclude=True)
    reviewer_key: str = Field(default="", repr=False, exclude=True)
    openai_api_key: str = Field(default="", repr=False, exclude=True)
    openai_model: str = "gpt-5-mini"
    demo_mode: bool = True
    database_path: str = "data/agent_runs.db"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def mode(self) -> str:
        return "demo" if self.demo_mode else "live"

    @property
    def reviewer_enabled(self) -> bool:
        return (
            bool(self.reviewer_key.strip())
            and self.reviewer_key.strip() != self.api_key.strip()
            and (self.demo_mode or self.reviewer_key.strip() not in _PUBLIC_KEYS)
        )

    @property
    def configuration_error(self) -> str | None:
        if not self.demo_mode and not self.openai_api_key.strip():
            return "OPENAI_API_KEY is required in live mode"
        if not self.api_key.strip() or (
            not self.demo_mode and self.api_key.strip() in _PUBLIC_KEYS
        ):
            return "Set a private API_KEY for this environment"
        if (not self.demo_mode or self.reviewer_key) and not self.reviewer_enabled:
            return "Use a distinct REVIEWER_KEY and replace public placeholders for live mode"
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
