"""Connection to a language model: Azure AI Foundry (an Azure OpenAI-style deployment) or the Anthropic API with an API key.

Set up once by the Platform Admin. Only non-secret settings are stored (provider, endpoint, deployment or model name, API version and the
NAME of the server environment variable that holds the key). The key itself is never accepted from a form, stored, logged or returned.

What may be sent to the model is decided by the callers, not here: the platform's rule (decided 2026-11-19) is field names, types and
other metadata only, never record values, and model output is a proposal that goes through the same checks and human approval as any
other. The connection test sends one fixed sentence and nothing from the platform. Endpoints are limited to Azure AI hosts for Foundry
and api.anthropic.com for Anthropic, redirects are never followed, so a mistyped or hostile address cannot receive the key.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

import httpx

_DDL = """
CREATE TABLE IF NOT EXISTS ai_connection_config (
    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
    provider TEXT NOT NULL, endpoint TEXT NOT NULL, deployment TEXT NOT NULL, api_version TEXT NOT NULL, key_env_var TEXT NOT NULL,
    status TEXT NOT NULL, checked_utc TEXT, check_detail TEXT, latency_ms INTEGER, configured_by TEXT NOT NULL, configured_utc TEXT NOT NULL
)
"""
FIELDS = ("provider", "endpoint", "deployment", "api_version", "key_env_var")
FOUNDRY, ANTHROPIC = "azure-foundry", "anthropic"
PROVIDERS = {FOUNDRY: "Azure AI Foundry", ANTHROPIC: "Anthropic API"}
ANTHROPIC_ENDPOINT = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_API_VERSION = "2024-10-21"
DEFAULT_ENV = {FOUNDRY: "AI_FOUNDRY_API_KEY", ANTHROPIC: "AI_ANTHROPIC_API_KEY"}
FOUNDRY_HOST = re.compile(r"^https://[a-z0-9][a-z0-9-]{0,62}\.(openai\.azure\.com|services\.ai\.azure\.com|cognitiveservices\.azure\.com)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
VERSION = re.compile(r"^\d{4}-\d{2}-\d{2}(-preview)?$")
ENV_VAR = re.compile(r"^AI_[A-Z0-9_]{1,50}$")
TEST_PROMPT = "Reply with the single word OK."
MAX_REPLY_CHARS = 20_000


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_DDL)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate(values: Dict[str, str]) -> Dict[str, str]:
    v = {k: str(values.get(k, "")).strip() for k in FIELDS}
    if v["provider"] not in PROVIDERS:
        raise ValueError("Choose Azure AI Foundry or the Anthropic API.")
    v["key_env_var"] = v["key_env_var"] or DEFAULT_ENV[v["provider"]]
    if not ENV_VAR.match(v["key_env_var"]):
        raise ValueError("The API key is read from a server environment variable whose name starts with AI_ (for example AI_FOUNDRY_API_KEY). "
                         "Never type the key itself here.")
    if not NAME.match(v["deployment"]):
        raise ValueError("Enter the " + ("deployment name from Foundry." if v["provider"] == FOUNDRY else "model name, for example claude-sonnet-4-5."))
    if v["provider"] == ANTHROPIC:
        v["endpoint"], v["api_version"] = ANTHROPIC_ENDPOINT, ANTHROPIC_VERSION
        return v
    v["endpoint"] = v["endpoint"].lower().rstrip("/")
    v["api_version"] = v["api_version"] or DEFAULT_API_VERSION
    if not FOUNDRY_HOST.match(v["endpoint"]):
        raise ValueError("The Foundry endpoint must look like https://<resource>.openai.azure.com (or .services.ai.azure.com, "
                         ".cognitiveservices.azure.com), with no path.")
    if not VERSION.match(v["api_version"]):
        raise ValueError("API version looks like 2024-10-21.")
    return v


def get_config(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    ensure_table(conn)
    row = conn.execute("SELECT * FROM ai_connection_config WHERE config_id = 1").fetchone()
    if not row:
        return None
    cfg = dict(row)
    cfg["provider_label"] = PROVIDERS.get(cfg["provider"], cfg["provider"])
    cfg["key_present"] = bool(os.environ.get(cfg["key_env_var"]))
    return cfg


def save(conn: sqlite3.Connection, actor: str, values: Dict[str, str]) -> Dict[str, Any]:
    """Save settings (status CONFIGURED). Any change clears an earlier successful test."""
    ensure_table(conn)
    v = validate(values)
    conn.execute("DELETE FROM ai_connection_config WHERE config_id = 1")
    conn.execute("INSERT INTO ai_connection_config (config_id, " + ", ".join(FIELDS) + ", status, configured_by, configured_utc) VALUES (1, "
                 + ", ".join("?" for _ in FIELDS) + ", 'CONFIGURED', ?, ?)", (*[v[k] for k in FIELDS], actor, _now()))
    return get_config(conn)


def remove(conn: sqlite3.Connection) -> None:
    ensure_table(conn)
    conn.execute("DELETE FROM ai_connection_config WHERE config_id = 1")


def _default_http(method: str, url: str, **kw) -> httpx.Response:
    from control_plane import connection_health
    return connection_health.http_request("AI model", lambda: httpx.Client(timeout=45.0, follow_redirects=False), method, url, **kw)


def _request(cfg: Dict[str, Any], system: str, user: str, max_tokens: int):
    key = os.environ.get(cfg["key_env_var"], "")
    if not key:
        raise ValueError(f"The server has no value for {cfg['key_env_var']}. Set it in the server environment and restart.")
    if cfg["provider"] == ANTHROPIC:
        body: Dict[str, Any] = {"model": cfg["deployment"], "max_tokens": max_tokens, "messages": [{"role": "user", "content": user}]}
        if system:
            body["system"] = system
        return (f"{ANTHROPIC_ENDPOINT}/v1/messages", {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}, body)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    return (f"{cfg['endpoint']}/openai/deployments/{cfg['deployment']}/chat/completions?api-version={cfg['api_version']}",
            {"api-key": key, "content-type": "application/json"}, {"messages": messages, "max_completion_tokens": max_tokens})


def _text(cfg: Dict[str, Any], payload: Dict[str, Any]) -> str:
    if cfg["provider"] == ANTHROPIC:
        return "".join(b.get("text", "") for b in payload.get("content") or [] if b.get("type") == "text")
    choices = payload.get("choices") or [{}]
    return str((choices[0].get("message") or {}).get("content") or "")


def _explain(cfg: Dict[str, Any], resp: httpx.Response) -> str:
    code = resp.status_code
    where = PROVIDERS[cfg["provider"]]
    if code in (401, 403):
        return f"{where} rejected the key (expired, revoked, mistyped, or without access to this resource)."
    if code == 404:
        return (f"{where} does not know the deployment '{cfg['deployment']}' at this endpoint. Check the deployment name and the endpoint." if cfg["provider"] == FOUNDRY
                else f"{where} does not know the model '{cfg['deployment']}'.")
    if code == 429:
        return f"{where} is rate limiting this key or deployment. Try again shortly."
    if code == 400:
        return f"{where} refused the request (HTTP 400). Check the API version and that the deployment is a chat model."
    return f"{where} returned HTTP {code}."


def complete(conn: sqlite3.Connection, system: str, user: str, max_tokens: int = 512,
             http: Callable[..., httpx.Response] = _default_http) -> str:
    """One model call using the saved connection; returns the reply text. Raises ValueError with a safe message when it cannot be done.
    Callers send metadata only (field names, types, rule text), never record values."""
    cfg = get_config(conn)
    if not cfg or cfg["status"] != "CONNECTED":
        raise ValueError("The AI connection is not set up and tested (Platform setup, AI model).")
    url, headers, body = _request(cfg, system, user, max(1, min(int(max_tokens), 4096)))
    resp = http("POST", url, headers=headers, json=body)
    if resp.status_code != 200:
        raise ValueError(_explain(cfg, resp))
    try:
        return _text(cfg, resp.json())[:MAX_REPLY_CHARS]
    except ValueError:
        raise ValueError("The model answered with something that is not JSON.")


def test_connection(conn: sqlite3.Connection, http: Callable[..., httpx.Response] = _default_http) -> Dict[str, Any]:
    """Send one fixed sentence and record CONNECTED or FAILED with a safe message. Nothing from the platform is sent."""
    cfg = get_config(conn)
    if not cfg:
        raise ValueError("Save the AI model settings first.")
    started = time.monotonic()
    latency: Optional[int] = None
    try:
        url, headers, body = _request(cfg, "", TEST_PROMPT, 16)
        resp = http("POST", url, headers=headers, json=body)
        latency = int((time.monotonic() - started) * 1000)
        if resp.status_code != 200:
            status, detail = "FAILED", _explain(cfg, resp)
        else:
            try:
                reply = _text(cfg, resp.json()).strip()
            except ValueError:
                reply = ""
            if reply:
                status, detail = "CONNECTED", f"{cfg['provider_label']} answered from '{cfg['deployment']}' in {latency} ms."
            else:
                status, detail = "FAILED", f"{cfg['provider_label']} answered but returned no text. Check that '{cfg['deployment']}' is a chat model."
    except ValueError as exc:
        status, detail = "FAILED", str(exc)
    except httpx.HTTPError as exc:
        reason = re.sub(r"\s+", " ", str(exc))[:140]
        hint = (" Likely a proxy or TLS inspection on this network: the container must trust the proxy certificate."
                if "CERTIFICATE" in reason.upper() or "SSL" in reason.upper() else "")
        status, detail = "FAILED", f"Could not reach {cfg['provider_label']} ({type(exc).__name__}: {reason}).{hint}"
    conn.execute("UPDATE ai_connection_config SET status = ?, checked_utc = ?, check_detail = ?, latency_ms = ? WHERE config_id = 1",
                 (status, _now(), detail, latency))
    return get_config(conn)
