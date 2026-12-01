"""Resolve the existing local API configuration without copying credentials."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import tomli


@dataclass(frozen=True)
class ApiSettings:
    source: str
    model: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    credential_source: str
    headers: dict = field(default_factory=dict, repr=False)
    query: dict = field(default_factory=dict, repr=False)

    def summary(self):
        url = urlsplit(self.base_url)
        return {
            "configured": True,
            "source": self.source,
            "model": self.model,
            "base_url": urlunsplit((url.scheme, url.netloc, url.path, "", "")),
            "credential_source": self.credential_source,
            "wire_api": "responses",
        }


def _validate(settings):
    url = urlsplit(settings.base_url)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("API base URL must be HTTP(S) without embedded credentials")
    if not settings.model or not settings.api_key:
        raise ValueError("API model or credential is missing")
    return settings


def load_settings(source="codex", *, codex_home=None, environ=None):
    env = os.environ if environ is None else environ
    if source == "env":
        return _validate(ApiSettings(
            source="environment",
            model=env.get("OPENAI_MODEL", "gpt-6-astra"),
            base_url=env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            api_key=env.get("OPENAI_API_KEY", ""),
            credential_source="OPENAI_API_KEY",
        ))
    if source != "codex":
        raise ValueError("Unknown API configuration source")
    home = Path(codex_home or env.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        config = tomli.loads((home / "config.toml").read_text())
    except (OSError, tomli.TOMLDecodeError) as exc:
        raise ValueError("Cannot read valid Codex config.toml") from exc
    profile = config.get("profile")
    if profile:
        override = config.get("profiles", {}).get(profile)
        if not isinstance(override, dict):
            raise ValueError("Configured Codex profile does not exist")
        config = {**config, **override}
    provider_name = config.get("model_provider", "openai")
    if provider_name == "openai":
        provider = {"base_url": "https://api.openai.com/v1", "requires_openai_auth": True}
    else:
        provider = config.get("model_providers", {}).get(provider_name)
        if not isinstance(provider, dict):
            raise ValueError("Configured Codex model provider does not exist")
    if provider.get("wire_api", "responses") != "responses":
        raise ValueError("The selected provider is not configured for Responses API")
    if provider.get("experimental_bearer_token"):
        key = provider["experimental_bearer_token"]
        origin = "Codex provider bearer token"
    elif provider.get("env_key"):
        key = env.get(provider["env_key"], "")
        origin = provider["env_key"]
    elif provider.get("requires_openai_auth"):
        try:
            auth = json.loads((home / "auth.json").read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Cannot read valid Codex auth.json") from exc
        key = auth.get("OPENAI_API_KEY", "")
        if not key:
            raise ValueError("Codex has no reusable API key; OAuth credentials are not reused")
        origin = "Codex auth.json API key"
    else:
        raise ValueError("Provider has no supported API credential source")
    headers = dict(provider.get("http_headers", {}))
    for header, variable in provider.get("env_http_headers", {}).items():
        if not env.get(variable):
            raise ValueError(f"Missing configured header environment variable: {variable}")
        headers[header] = env[variable]
    return _validate(ApiSettings(
        source=f"codex:{provider_name}", model=config.get("model", ""),
        base_url=provider.get("base_url", ""), api_key=key,
        credential_source=origin, headers=headers,
        query=dict(provider.get("query_params", {})),
    ))


def probe_api(settings):
    """Verify one tool round trip. No robot state, images or SDK are used."""
    from openai import OpenAI

    tool = {
        "type": "function", "name": "connection_probe",
        "description": "Return ok=true for this API connectivity test. No external action is performed.",
        "parameters": {"type": "object", "properties": {"ok": {"type": "boolean", "enum": [True]}}, "required": ["ok"], "additionalProperties": False},
        "strict": True,
    }
    prompt = [{"role": "user", "content": "Connectivity test only. Call connection_probe with ok=true."}]
    with OpenAI(api_key=settings.api_key, base_url=settings.base_url,
                default_headers=settings.headers, default_query=settings.query,
                timeout=25, max_retries=0) as client:
        response = client.responses.create(
            model=settings.model, input=prompt, tools=[tool],
            tool_choice={"type": "function", "name": "connection_probe"},
            parallel_tool_calls=False, max_output_tokens=512,
            reasoning={"effort": "low"}, store=False,
        )
        calls = [item for item in response.output if item.type == "function_call"]
        valid = len(calls) == 1 and calls[0].name == "connection_probe"
        if valid:
            try:
                valid = json.loads(calls[0].arguments) == {"ok": True}
            except json.JSONDecodeError:
                valid = False
        result = {"api": settings.summary(), "requested_model": settings.model,
                  "reported_model": response.model, "response_status": response.status,
                  "tool_call_verified": valid, "tool_result_round_trip_verified": False,
                  "robot_commands_sent": 0, "robot_images_sent": 0}
        if valid:
            final = client.responses.create(
                model=settings.model,
                input=prompt + list(response.output) + [{"type": "function_call_output", "call_id": calls[0].call_id, "output": '{"ok":true}'}],
                instructions="The connectivity tool returned success. Reply with exactly API_OK.",
                tools=[tool], tool_choice="none", max_output_tokens=256,
                reasoning={"effort": "low"}, store=False,
            )
            result["tool_result_round_trip_verified"] = final.output_text.strip() == "API_OK"
            result["final_response_status"] = final.status
        result["ok"] = result["tool_call_verified"] and result["tool_result_round_trip_verified"]
        return result
