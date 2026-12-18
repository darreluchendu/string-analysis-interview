"""Integration tests for the HTTP API (routing, validation, size limit, errors)."""

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import JsonLogFormatter, create_app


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
        error = res.json()["error"]
        assert error["code"] == "validation_error"
        assert "fake_analysis" in error["message"]
        assert "word_count" in error["details"]["valid_analyses"]

    def test_empty_analyses_param_rejected(self, client):
        res = client.post("/analyze?analyses=", json={"text": "hi"})
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"

    def test_missing_analyses_param_rejected(self, client):
        res = client.post("/analyze", json={"text": "hi"})
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"


class TestSizeLimit:
    def test_over_limit_returns_413_envelope(self, small_client):
        res = post_analyze(small_client, "x" * 51)
        assert res.status_code == 413
        error = res.json()["error"]
        assert error["code"] == "input_too_large"
        assert error["details"]["max_input_chars"] == 50
        assert error["details"]["received_chars"] == 51

    def test_exactly_at_limit_is_accepted(self, small_client):
        res = post_analyze(small_client, "x" * 50)
        assert res.status_code == 200

    def test_oversized_body_rejected_before_routing(self, small_client):
        # max_input_bytes for a 50-char limit is 50*12+4096 = 4696.
        # A body above that must be rejected by the content-length guard,
        # i.e. without the route ever running.
        huge = "y" * 5000
        res = post_analyze(small_client, huge)
        assert res.status_code == 413
        assert res.json()["error"]["code"] == "input_too_large"

    def test_escaped_unicode_at_exactly_the_limit_is_accepted(self, client):
        # regression: json.dumps escapes non-ASCII (\uXXXX = 6-12 bytes/char),
        # so the byte bound must survive escaped input at the documented limit.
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
        error = res.json()["error"]
        assert error["code"] == "validation_error"
        assert any("text" in detail["field"] for detail in error["details"])

    def test_text_wrong_type(self, client):
        res = client.post("/analyze?analyses=word_count", json={"text": 123})
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"

    def test_malformed_json(self, client):
        res = client.post(
            "/analyze?analyses=word_count",
            content=b"{not json",
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"


class TestErrorEnvelope:
    def test_every_error_has_the_same_shape(self, client):
        for res in (
            client.post("/analyze?analyses=word_count", json={}),  # 422
            post_analyze(client, "hi", "nope"),  # 422
            client.get("/nope"),  # 404
            client.put("/analyze?analyses=word_count"),  # 405
        ):
            body = res.json()
            assert set(body) == {"error"}, f"unexpected shape for {res.status_code}"
            assert {"code", "message"} <= set(body["error"])

    def test_unknown_route_is_404_envelope(self, client):
        res = client.get("/nope")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "not_found"

    def test_wrong_method_is_405_envelope(self, client):
        res = client.put("/analyze?analyses=word_count")
        assert res.status_code == 405
        assert res.json()["error"]["code"] == "method_not_allowed"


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


class TestUnhandledErrors:
    def test_500_uses_envelope_without_leaking_internals(self, monkeypatch):
        # Make one analysis explode to prove the generic handler keeps
        # details server-side. Patched before create_app so build_analyses
        # binds the broken function.
        def boom(text):
            raise RuntimeError("secret internal detail")

        monkeypatch.setattr("app.analysis.word_count", boom)
        app = create_app(Settings())
        test_client = TestClient(app, raise_server_exceptions=False)
        res = test_client.post("/analyze?analyses=word_count", json={"text": "hi"})
        assert res.status_code == 500
        error = res.json()["error"]
        assert error["code"] == "internal_error"
        assert "secret" not in res.text


class TestMetrics:
    def test_endpoint_exposes_counters_and_histogram(self, client):
        client.get("/health")
        post_analyze(client, "hello world")
        res = client.get("/metrics")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/plain")
        body = res.text
        assert "# TYPE sa_http_requests_total counter" in body
        assert 'sa_http_requests_total{method="GET",route="/health",status="200"}' in body
        assert 'sa_http_requests_total{method="POST",route="/analyze",status="200"}' in body
        assert 'sa_http_request_duration_ms_count{route="/analyze"}' in body
        assert 'sa_http_request_duration_ms_bucket{route="/analyze",le="+Inf"}' in body

    def test_unknown_paths_are_grouped(self, client):
        # labels must not carry raw paths (they could hold user data)
        client.get("/definitely-not-a-route")
        assert 'route="other"' in client.get("/metrics").text


class TestLogFormat:
    def test_json_formatter_emits_one_json_object(self):
        record = logging.LogRecord(
            name="string_analysis",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="analyze ok chars=%d",
            args=(7,),
            exc_info=None,
        )
        entry = json.loads(JsonLogFormatter().format(record))
        assert entry["level"] == "INFO"
        assert entry["logger"] == "string_analysis"
        assert entry["message"] == "analyze ok chars=7"
        assert "timestamp" in entry

    def test_json_formatter_includes_exception(self):
        try:
            raise ValueError("boom")
        except ValueError:
            exc_info = sys.exc_info()
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, exc_info)
        entry = json.loads(JsonLogFormatter().format(record))
        assert "ValueError: boom" in entry["exception"]

    def test_log_format_setting_is_validated(self):
        assert Settings(log_format="json").log_format == "json"
        with pytest.raises(ValidationError):
            Settings(log_format="yaml")
