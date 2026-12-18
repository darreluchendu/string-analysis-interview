"""Application settings: environment variables with the ``STRINGANALYSIS_``
prefix and sensible defaults (12-factor — only the environment changes)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, overridable via environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="STRINGANALYSIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # gt=0 so nonsense values fail loudly at startup, not at runtime.
    max_input_chars: int = Field(10_000, gt=0)
    reading_wpm: int = Field(220, gt=0)
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"

    @property
    def max_input_bytes(self) -> int:
        r"""Worst-case request body size: 12 bytes per character (the cost of
        ``\uXXXX``-escaping non-ASCII) plus envelope headroom. The route's
        character check stays authoritative; this bound only rejects bodies
        that could never contain valid input, before reading them."""
        return self.max_input_chars * 12 + 4096


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance — environment parsed once per process."""
    return Settings()
