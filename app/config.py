"""Application configuration.

Every setting comes from an environment variable (prefix ``STRINGANALYSIS_``)
with a sensible default, following the 12-factor principle: identical code in
dev, test and production; only the environment changes. A local ``.env`` file
can supply values; in production the orchestrator injects real env vars.
"""

from functools import lru_cache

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

    # Maximum accepted input length, in characters. Enforced with HTTP 413
    # (see app/main.py: content-length pre-check + route char check).
    # gt=0 so a nonsense value fails loudly at startup, not at runtime.
    max_input_chars: int = Field(10_000, gt=0)

    # Words-per-minute assumption used by the reading_time analysis.
    reading_wpm: int = Field(220, gt=0)

    # Python logging level name (DEBUG/INFO/WARNING/ERROR).
    log_level: str = "INFO"

    @property
    def max_input_bytes(self) -> int:
        r"""Upper bound for the raw request body, in bytes.

        Must accommodate the worst case of JSON escaping: clients that escape
        non-ASCII (Python's ``json.dumps`` default) expand each character to
        ``\uXXXX`` (6 bytes) or a surrogate pair (12 bytes). Hence 12 bytes
        per character plus headroom for the envelope. The route's character
        check remains the authoritative limit; this pre-check only rejects
        bodies that could never contain acceptable text, before reading them.
        """
        return self.max_input_chars * 12 + 4096


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance — environment parsed once per process."""
    return Settings()
