"""Application configuration.

Every setting comes from an environment variable (prefix ``STRINGANALYSIS_``)
with a sensible default, following the 12-factor principle: identical code in
dev, test and production; only the environment changes. A local ``.env`` file
can supply values; in production the orchestrator injects real env vars.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, overridable via environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="STRINGANALYSIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Maximum accepted input length, in characters. Enforced with HTTP 413
    # (see app/main.py: content-length pre-check + pydantic backstop).
    max_input_chars: int = 10_000

    # Words-per-minute assumption used by the reading_time analysis.
    reading_wpm: int = 220

    # Python logging level name (DEBUG/INFO/WARNING/ERROR).
    log_level: str = "INFO"

    @property
    def max_input_bytes(self) -> int:
        """Upper bound for the raw request body, in bytes.

        10,000 characters occupy at most 40,000 bytes in UTF-8 (4 bytes per
        character worst case), plus headroom for the JSON envelope. This is
        the cheap pre-check applied *before* any body is read, so oversized
        requests are rejected without being buffered.
        """
        return self.max_input_chars * 4 + 4096


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance — environment parsed once per process."""
    return Settings()
