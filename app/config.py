"""Application settings: environment variables with the ``STRINGANALYSIS_``
prefix, optional profile files from ``config/`` (12-factor — only the
environment changes)."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    SettingsConfigDict,
)

PROFILES = ("dev", "prod", "test")
_PROFILE_DIR = Path(__file__).resolve().parent.parent / "config"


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

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Layer order: init kwargs > real env vars > profile file > .env > defaults.

        ``STRINGANALYSIS_PROFILE`` (dev/prod/test) selects ``config/<profile>.env``;
        an unknown name or a missing file fails loudly at startup, like any bad value.
        """
        sources = [init_settings, env_settings]
        profile = os.environ.get("STRINGANALYSIS_PROFILE", "").strip().lower()
        if profile:
            if profile not in PROFILES:
                raise ValueError(
                    f"STRINGANALYSIS_PROFILE must be one of {', '.join(PROFILES)}, got {profile!r}"
                )
            path = _PROFILE_DIR / f"{profile}.env"
            if not path.is_file():
                raise ValueError(f"missing profile file: {path}")
            sources.append(DotEnvSettingsSource(settings_cls, env_file=path))
        sources.extend([dotenv_settings, file_secret_settings])
        return tuple(sources)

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
