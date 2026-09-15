"""OpenRouter client for structured output, adapted from research_gaps/modules/llm.py."""

import json
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from server_agent.models import Diagnosis, HealthReport

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}
TIMEOUT = 120.0

T = TypeVar("T", bound=BaseModel)

SYSTEM_PROMPT = """You are a Linux sysadmin diagnosing a home server (Ubuntu, services in Docker \
managed with `docker compose`). You are given the server-health JSON, the full text report, and \
logs/status output for failing components. Identify each critical problem, its most likely cause \
based only on the evidence provided, and a concrete fix. Say when the evidence is insufficient \
rather than guessing. Use UK English and keep it brief: this is read on a phone."""


class TransientLLMError(Exception):
    """A failure worth retrying: rate limiting, a provider blip, or unparseable output."""


def _strictify(schema: dict[str, Any]) -> dict[str, Any]:
    """Rewrites a pydantic JSON schema for strict structured output (all fields required, no extras)."""
    if schema.get("type") == "object" or "properties" in schema:
        schema["additionalProperties"] = False
        schema["required"] = list(schema.get("properties", {}).keys())
        for subschema in schema.get("properties", {}).values():
            _strictify(subschema)
    if isinstance(schema.get("items"), dict):
        _strictify(schema["items"])
    for definition in (schema.get("$defs") or {}).values():
        _strictify(definition)
    return schema


def _response_format(model: type[BaseModel]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": model.__name__, "strict": True, "schema": _strictify(model.model_json_schema())},
    }


@retry(
    retry=retry_if_exception_type(TransientLLMError),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, max=30),
    reraise=True,
)
def complete_structured(api_key: str, model: str, messages: list[dict[str, str]], response_model: type[T]) -> T:
    payload = {
        "model": model,
        "messages": messages,
        "response_format": _response_format(response_model),
        # Stop OpenRouter falling back to a provider that ignores the schema
        "provider": {"require_parameters": True},
    }
    headers = {"Authorization": f"Bearer {api_key}", "X-Title": "Server Agent"}
    try:
        response = httpx.post(OPENROUTER_URL, json=payload, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise TransientLLMError(f"Network error calling OpenRouter: {e}") from e

    if response.status_code in RETRYABLE_STATUS:
        raise TransientLLMError(f"OpenRouter returned {response.status_code}: {response.text[:300]}")
    if response.status_code >= 400:
        # 400/401/402 are configuration problems; retrying will not help
        raise RuntimeError(f"OpenRouter returned {response.status_code}: {response.text[:500]}")

    data = response.json()
    if data.get("error"):
        raise TransientLLMError(f"OpenRouter error: {data['error']}")
    choices = data.get("choices") or []
    content = choices[0].get("message", {}).get("content") if choices else None
    if not content:
        raise TransientLLMError(f"OpenRouter returned no content: {str(data)[:300]}")

    try:
        return response_model.model_validate_json(content)
    except ValidationError as e:
        raise TransientLLMError(f"Model output did not match {response_model.__name__}: {e}") from e


def diagnose(
    api_key: str, model: str, report: HealthReport, raw_json: str, full_report: str, context: dict[str, str]
) -> Diagnosis:
    context_text = "\n\n".join(f"$ {cmd}\n{output}" for cmd, output in context.items()) or "(none gathered)"
    user = (
        f"Critical issues:\n{json.dumps(report.criticals, indent=2)}\n\n"
        f"Warnings:\n{json.dumps(report.warnings, indent=2)}\n\n"
        f"Full report:\n{full_report}\n\n"
        f"Context commands:\n{context_text}\n\n"
        f"server-health JSON:\n{raw_json}"
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
    return complete_structured(api_key, model, messages, Diagnosis)
