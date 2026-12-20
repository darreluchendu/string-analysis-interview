"""Profile-based configuration: profile files, precedence, loud failure."""

import pytest

from app.config import Settings

_ENV_NAMES = ("MAX_INPUT_CHARS", "READING_WPM")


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


def test_test_profile_keeps_limits_tiny(clean_env):
    clean_env.setenv("STRINGANALYSIS_PROFILE", "test")
    settings = Settings()
    assert settings.max_input_chars == 50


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
