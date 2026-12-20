"""Integration tests for the HTTP API (routing, validation, size limit, errors)."""

import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    """Default-limit app (10,000 chars), same as production defaults."""
    return TestClient(create_app(Settings()))


@pytest.fixture
def small_client() -> TestClient:
    """App with a 50-character limit — fast, deterministic size tests."""
    return TestClient(create_app(Settings(max_input_chars=50)))


def post_analyze(client, text, analyses="word_count", **kwargs):
    return client.post(f"/analyze?analyses={analyses}", json={"text": text}, **kwargs)


class TestHappyPath:
    def test_word_count(self, client):
        res = post_analyze(client, "hello world")
        assert res.status_code == 200
        body = res.json()
        assert body["analyses"] == ["word_count"]
        assert body["results"]["word_count"] == 2
        assert body["meta"]["input_chars"] == 11
        assert body["meta"]["processing_ms"] >= 0

    def test_multiple_analyses(self, client):
        res = post_analyze(client, "The cat sat. The dog ran!", "char_count,top_words")
        assert res.status_code == 200
        results = res.json()["results"]
        assert set(results) == {"char_count", "top_words"}
        assert results["char_count"]["total"] == len("The cat sat. The dog ran!")
        assert results["top_words"][0] == {"word": "the", "count": 2}

    def test_all_five_analyses(self, client):
        all_five = "word_count,char_count,sentence_count,reading_time,top_words"
        res = post_analyze(client, "Hello world. How are you?", all_five)
        assert res.status_code == 200
        assert set(res.json()["results"]) == {
            "word_count",
            "char_count",
            "sentence_count",
            "reading_time",
            "top_words",
        }

    def test_empty_text_is_valid(self, client):
        res = post_analyze(client, "")
        assert res.status_code == 200
        assert res.json()["results"]["word_count"] == 0

    def test_unicode_input(self, client):
        res = post_analyze(client, "héllo wörld", "word_count,char_count")
        assert res.status_code == 200
        assert res.json()["results"]["word_count"] == 2
        assert res.json()["results"]["char_count"]["total"] == 11


class TestQueryParameterHandling:
    def test_case_insensitive_names(self, client):
        res = post_analyze(client, "hi there", "WORD_COUNT")
        assert res.status_code == 200
        assert res.json()["analyses"] == ["word_count"]

    def test_whitespace_around_names_tolerated(self, client):
        res = post_analyze(client, "hi", " word_count , top_words ")
        assert res.status_code == 200
        assert res.json()["analyses"] == ["word_count", "top_words"]

    def test_duplicates_collapsed_order_preserved(self, client):
        res = post_analyze(client, "hi", "top_words,word_count,word_count")
        assert res.status_code == 200
        assert res.json()["analyses"] == ["top_words", "word_count"]

    def test_unknown_analysis_rejected_with_valid_list(self, client):
        res = post_analyze(client, "hi", "word_count,fake_analysis")
        assert res.status_code == 422
        assert "fake_analysis" in res.json()["detail"]
        assert "word_count" in res.json()["detail"]

    def test_empty_analyses_param_rejected(self, client):
        res = client.post("/analyze?analyses=", json={"text": "hi"})
        assert res.status_code == 422
        assert res.json()["detail"] == "Select at least one analysis."

    def test_missing_analyses_param_rejected(self, client):
        res = client.post("/analyze", json={"text": "hi"})
        assert res.status_code == 422
        assert isinstance(res.json()["detail"], list)


class TestSizeLimit:
    def test_over_limit_returns_413(self, small_client):
        res = post_analyze(small_client, "x" * 51)
        assert res.status_code == 413
        assert res.json()["detail"] == "Input exceeds the 50-character limit."

    def test_exactly_at_limit_is_accepted(self, small_client):
        res = post_analyze(small_client, "x" * 50)
        assert res.status_code == 200

    def test_escaped_unicode_at_exactly_the_limit_is_accepted(self, client):
        # JSON escapes non-ASCII, then FastAPI decodes it before the route checks length.
        text = "你" * 10_000  # exactly at the default limit
        body = json.dumps({"text": text})  # ensure_ascii=True default
        assert len(body) > 40_000  # the escape expansion this test exists for
        res = client.post(
            "/analyze?analyses=word_count",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 200
        assert res.json()["meta"]["input_chars"] == 10_000

    def test_default_limit_documented_in_health(self, client):
        res = client.get("/health")
        assert res.status_code == 200
        assert res.json()["max_input_chars"] == 10_000


class TestBodyValidation:
    def test_missing_text_field(self, client):
        res = client.post("/analyze?analyses=word_count", json={})
        assert res.status_code == 422
        assert any("text" in detail["loc"] for detail in res.json()["detail"])

    def test_text_wrong_type(self, client):
        res = client.post("/analyze?analyses=word_count", json={"text": 123})
        assert res.status_code == 422
        assert isinstance(res.json()["detail"], list)

    def test_malformed_json(self, client):
        res = client.post(
            "/analyze?analyses=word_count",
            content=b"{not json",
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 422
        assert isinstance(res.json()["detail"], list)


class TestHealth:
    def test_health_reports_status_and_catalogue(self, client):
        res = client.get("/health")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["version"] == "1.0.0"
        assert "word_count" in body["analyses"]

    def test_ui_is_served_at_root(self, client):
        res = client.get("/")
        assert res.status_code == 200
        assert "String Analysis" in res.text
