"""AI model connection: Azure AI Foundry or the Anthropic API, key only from a server environment variable."""
import asyncio
import json
import sqlite3

import httpx
import pytest

from control_plane.services import ai_connection as ac

FOUNDRY = {"provider": "azure-foundry", "endpoint": "https://My-Res.openai.azure.com/", "deployment": "gpt-4o-mini", "api_version": "", "key_env_var": ""}
CLAUDE = {"provider": "anthropic", "endpoint": "https://evil.example", "deployment": "claude-sonnet-4-5", "api_version": "x", "key_env_var": ""}
KEY = "sk-test-not-a-real-key"


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv("AI_FOUNDRY_API_KEY", KEY)
    monkeypatch.setenv("AI_ANTHROPIC_API_KEY", KEY)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    return c


class Http:
    def __init__(self, response):
        self.response, self.calls = response, []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _ok_foundry():
    return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})


def test_foundry_settings_are_normalised_and_anthropic_is_pinned_to_its_own_host():
    v = ac.validate(FOUNDRY)
    assert v["endpoint"] == "https://my-res.openai.azure.com" and v["api_version"] == ac.DEFAULT_API_VERSION and v["key_env_var"] == "AI_FOUNDRY_API_KEY"
    a = ac.validate(CLAUDE)
    assert a["endpoint"] == "https://api.anthropic.com" and a["key_env_var"] == "AI_ANTHROPIC_API_KEY" and a["api_version"] == ac.ANTHROPIC_VERSION


@pytest.mark.parametrize("key,bad", [("endpoint", "https://evil.example"), ("endpoint", "http://x.openai.azure.com"), ("endpoint", "https://x.openai.azure.com/path"),
                                     ("endpoint", "https://x.openai.azure.com.evil.example"), ("provider", "openai"), ("deployment", "a b"), ("deployment", ""),
                                     ("api_version", "latest"), ("key_env_var", "sk-realkeypastedbymistake"), ("key_env_var", "POSTGRES_PASSWORD")])
def test_bad_settings_are_refused_before_anything_is_saved(conn, key, bad):
    with pytest.raises(ValueError):
        ac.validate({**FOUNDRY, key: bad})
    assert ac.get_config(conn) is None


def test_foundry_test_sends_one_fixed_sentence_with_the_key_only_in_a_header(conn):
    ac.save(conn, "admin", FOUNDRY)
    http = Http(_ok_foundry())
    cfg = ac.test_connection(conn, http)
    method, url, kw = http.calls[0]
    assert cfg["status"] == "CONNECTED" and "gpt-4o-mini" in cfg["check_detail"] and cfg["latency_ms"] is not None
    assert method == "POST" and url == "https://my-res.openai.azure.com/openai/deployments/gpt-4o-mini/chat/completions?api-version=2024-10-21"
    assert kw["headers"]["api-key"] == KEY and KEY not in url and KEY not in json.dumps(kw["json"])
    assert kw["json"]["messages"] == [{"role": "user", "content": ac.TEST_PROMPT}]
    assert KEY not in json.dumps({k: v for k, v in cfg.items()})


def test_anthropic_test_uses_the_messages_api(conn):
    ac.save(conn, "admin", CLAUDE)
    http = Http(httpx.Response(200, json={"content": [{"type": "text", "text": "OK"}]}))
    cfg = ac.test_connection(conn, http)
    _, url, kw = http.calls[0]
    assert cfg["status"] == "CONNECTED" and url == "https://api.anthropic.com/v1/messages"
    assert kw["headers"]["x-api-key"] == KEY and kw["headers"]["anthropic-version"] == ac.ANTHROPIC_VERSION and kw["json"]["model"] == "claude-sonnet-4-5"


@pytest.mark.parametrize("code,words", [(401, "rejected the key"), (403, "rejected the key"), (404, "deployment 'gpt-4o-mini'"), (429, "rate limiting"),
                                        (400, "API version"), (500, "HTTP 500")])
def test_failures_are_explained_without_echoing_the_response_body(conn, code, words):
    ac.save(conn, "admin", FOUNDRY)
    cfg = ac.test_connection(conn, Http(httpx.Response(code, json={"error": {"message": "secret detail " + KEY}})))
    assert cfg["status"] == "FAILED" and words in cfg["check_detail"] and KEY not in cfg["check_detail"] and "secret detail" not in cfg["check_detail"]


def test_missing_key_unreachable_service_and_empty_reply_fail_safely(conn, monkeypatch):
    ac.save(conn, "admin", FOUNDRY)
    monkeypatch.delenv("AI_FOUNDRY_API_KEY")
    cfg = ac.test_connection(conn, Http(_ok_foundry()))
    assert cfg["status"] == "FAILED" and "AI_FOUNDRY_API_KEY" in cfg["check_detail"] and cfg["key_present"] is False
    monkeypatch.setenv("AI_FOUNDRY_API_KEY", KEY)
    assert "Could not reach" in ac.test_connection(conn, Http(httpx.ConnectError("boom")))["check_detail"]
    empty = ac.test_connection(conn, Http(httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})))
    assert empty["status"] == "FAILED" and "no text" in empty["check_detail"]


def test_complete_needs_a_tested_connection_and_returns_the_reply(conn):
    with pytest.raises(ValueError, match="not set up"):
        ac.complete(conn, "s", "u")
    ac.save(conn, "admin", FOUNDRY)
    with pytest.raises(ValueError, match="not set up"):
        ac.complete(conn, "s", "u")  # saved but never tested
    ac.test_connection(conn, Http(_ok_foundry()))
    http = Http(httpx.Response(200, json={"choices": [{"message": {"content": "SELECT 1"}}]}))
    assert ac.complete(conn, "You write SQL.", "Field names only.", 99999, http) == "SELECT 1"
    body = http.calls[0][2]["json"]
    assert body["max_completion_tokens"] == 4096 and body["messages"][0] == {"role": "system", "content": "You write SQL."}
    with pytest.raises(ValueError, match="rate limiting"):
        ac.complete(conn, "s", "u", http=Http(httpx.Response(429, json={})))


def test_saving_again_clears_the_earlier_test_and_remove_deletes_the_settings(conn):
    ac.save(conn, "admin", FOUNDRY)
    ac.test_connection(conn, Http(_ok_foundry()))
    assert ac.save(conn, "admin", {**FOUNDRY, "deployment": "other"})["status"] == "CONFIGURED"
    ac.remove(conn)
    assert ac.get_config(conn) is None


def test_the_page_and_routes_are_platform_admin_only_and_never_show_the_key(monkeypatch, tmp_path):
    import control_plane.db as db
    from ui import app as app_module
    from ui.role_policy import allowed_roles_for, PLATFORM_ONLY_PAGES
    assert "/ai-setup" in PLATFORM_ONLY_PAGES
    for path in ("/api/ai/connection", "/api/ai/connection/test", "/api/ai/connection/remove"):
        assert allowed_roles_for("POST", path) == allowed_roles_for("POST", "/api/git/connection")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ai.db")
    monkeypatch.setenv("AI_FOUNDRY_API_KEY", KEY)
    app_module.session_mgr.active_sessions["sid"] = {"role": "Platform Admin", "name": "Pat", "email": "p@b.c"}
    app_module.session_mgr.active_sessions["sid2"] = {"role": "Migration Analyst", "name": "Ann", "email": "a@b.c"}

    async def go():
        t = httpx.ASGITransport(app=app_module.app)
        async with httpx.AsyncClient(transport=t, base_url="http://testserver", cookies={"session_id": "sid"}) as c:
            bad = await c.post("/api/ai/connection", data={**FOUNDRY, "endpoint": "https://evil.example"}, follow_redirects=False)
            good = await c.post("/api/ai/connection", data=FOUNDRY, follow_redirects=False)
            page = await c.get("/ai-setup")
        async with httpx.AsyncClient(transport=t, base_url="http://testserver", cookies={"session_id": "sid2"}) as c2:
            denied = await c2.post("/api/ai/connection", data=FOUNDRY, follow_redirects=False)
        return bad, good, page, denied
    bad, good, page, denied = asyncio.run(go())
    assert "error=" in bad.headers["location"] and bad.headers["location"].startswith("/ai-setup?")
    assert good.status_code == 303 and "notice=" in good.headers["location"]
    assert page.status_code == 200 and "gpt-4o-mini" in page.text and "present on the server" in page.text and KEY not in page.text
    assert denied.status_code in (302, 303, 403) and "notice=" not in denied.headers.get("location", "")
