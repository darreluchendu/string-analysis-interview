"""Profile-based configuration: profile files, precedence, loud failure."""

import pytest

from app.config import Settings

_ENV_NAMES = ("MAX_INPUT_CHARS", "READING_WPM", "LOG_LEVEL", "LOG_FORMAT")


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ambient profile/env vars, and no .env in scope (cwd is empty)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STRINGANALYSIS_PROFILE", raising=False)
    for name in _ENV_NAMES:
        monkeypatch.delenv(f"STRINGANALYSIS_{name}", raising=False)
    return monkeypatch


def test_defaults_without_profile(clean_env):
    settings = Settings()
    assert settings.max_input_chars == 10_000
    assert settings.log_level == "INFO"
    assert settings.log_format == "text"


def test_dev_profile(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "dev")
    settings = Settings()
    assert settings.log_level == "DEBUG"
    assert settings.max_input_chars == 10_000


def test_prod_profile_switches_logs_to_json(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "prod")
    settings = Settings()
    assert settings.log_format == "json"
    assert settings.log_level == "INFO"


def test_test_profile_keeps_limits_tiny(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "test")
    settings = Settings()
    assert settings.max_input_chars == 50
    assert settings.log_level == "WARNING"


def test_real_env_beats_profile_file(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "prod")
    clean_env.setenv("STRINGANALYSIS_MAX_INPUT_CHARS", "7")
    assert Settings().max_input_chars == 7


def test_init_kwargs_beat_everything(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "test")
    assert Settings(max_input_chars=99).max_input_chars == 99


def test_unknown_profile_fails_loudly(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "staging")
    with pytest.raises(ValueError, match="staging"):
        Settings()
