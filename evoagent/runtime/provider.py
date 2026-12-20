"""Trusted-host adapters for model providers used by REAL evaluations."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import Field

from evoagent.core.contracts import (
    ContractModel,
    EvaluationRole,
    ModelProfile,
    ProviderFailureCategory,
    ProviderRequestStatus,
)

_MAX_RESPONSE_BYTES = 262_144
_MAX_SOLUTION_BYTES = 100_000
_TOOL_NAME = "submit_code"
_CREDENTIAL_ENV = "EVOAGENT_PROVIDER_API_KEY"
_DEEPSEEK_HOST = "api.deepseek.com"


@dataclass(frozen=True)
class ProviderFailureDiagnostic:
    """Safe provider failure metadata; deliberately excludes request/response data."""

    category: Literal[
        "missing_key",
        "http_error",
        "connection_error",
        "timeout",
        "invalid_response",
    ]
    stage: Literal[
        "credential_preflight",
        "provider_request",
        "provider_http_response",
        "provider_connect",
        "response_parse",
        "tool_arguments",
    ]
    http_status: int | None = None

    def to_record(self) -> str:
        status = "none" if self.http_status is None else str(self.http_status)
        return (
            f"provider_failure category={self.category} stage={self.stage} "
            f"http_status={status}"
        )


class ProviderToolCall(ContractModel):
    """A single parsed provider tool call; raw provider responses are discarded."""

    name: str = Field(min_length=1, max_length=64)
    arguments: str = Field(max_length=110_000)
    input_tokens: int | None = Field(default=None, strict=True, ge=0)
    output_tokens: int | None = Field(default=None, strict=True, ge=0)


class ModelProviderError(RuntimeError):
    """A provider request failed without exposing its response or credentials."""

    def __init__(
        self,
        message: str,
        *,
        diagnostic: ProviderFailureDiagnostic | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic

    @property
    def diagnostic_record(self) -> str | None:
        return self.diagnostic.to_record() if self.diagnostic is not None else None


class ProviderCredentialError(ModelProviderError):
    """The trusted host process has no credential for the selected profile."""


class ProviderResponseError(ModelProviderError):
    """A provider returned an unsupported or oversized tool response."""


class CodingModelProvider(Protocol):
    def validate_ready(self) -> None: ...

    def request_tool_call(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> ProviderToolCall: ...


class ProviderRequestTracker(Protocol):
    """Persist a request reservation before sending and settle it afterward."""

    def reserve(
        self,
        task_id: str,
        role: EvaluationRole,
        *,
        input_token_reserve: int,
        output_token_limit: int,
    ) -> str: ...

    def mark_dispatched(self, request_id: str) -> None: ...

    def settle(
        self,
        request_id: str,
        *,
        status: ProviderRequestStatus,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        failure_category: ProviderFailureCategory | None = None,
        http_status: int | None = None,
        outcome_unknown: bool = False,
    ) -> None: ...


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


class OpenAICompatibleProvider:
    """Call a chat-completions endpoint using a credential held only in host env."""

    def __init__(self, profile: ModelProfile) -> None:
        if profile.provider_id != "openai-compatible":
            raise ValueError("OpenAICompatibleProvider requires an openai-compatible profile")
        self.profile = profile

    def validate_ready(self, environ: Mapping[str, str] | None = None) -> None:
        self._credential(environ)

    def request_tool_call(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> ProviderToolCall:
        if timeout_seconds <= 0:
            raise ProviderResponseError(
                "provider request exceeded its time budget",
                diagnostic=ProviderFailureDiagnostic("timeout", "provider_request"),
            )
        credential = self._credential()
        payload = _provider_payload(self.profile, system_prompt, user_prompt)
        request_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        request = Request(
            self.profile.provider_endpoint or "",
            data=request_body,
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with _open_without_redirects(request, timeout_seconds) as response:
                body = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise ProviderResponseError(
                "model provider request failed",
                diagnostic=ProviderFailureDiagnostic(
                    "http_error",
                    "provider_http_response",
                    status if isinstance(status, int) else None,
                ),
            ) from None
        except TimeoutError:
            raise ProviderResponseError(
                "model provider request timed out",
                diagnostic=ProviderFailureDiagnostic("timeout", "provider_request"),
            ) from None
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ProviderResponseError(
                    "model provider request timed out",
                    diagnostic=ProviderFailureDiagnostic("timeout", "provider_request"),
                ) from None
            raise ProviderResponseError(
                "model provider connection failed",
                diagnostic=ProviderFailureDiagnostic("connection_error", "provider_connect"),
            ) from None
        except OSError as exc:
            if isinstance(exc, TimeoutError):
                raise ProviderResponseError(
                    "model provider request timed out",
                    diagnostic=ProviderFailureDiagnostic("timeout", "provider_request"),
                ) from None
            raise ProviderResponseError(
                "model provider connection failed",
                diagnostic=ProviderFailureDiagnostic("connection_error", "provider_connect"),
            ) from None
        if len(body) > _MAX_RESPONSE_BYTES:
            raise ProviderResponseError(
                "model provider response exceeded its size limit",
                diagnostic=ProviderFailureDiagnostic("invalid_response", "response_parse"),
            )
        return _parse_tool_response(body)

    def _credential(self, environ: Mapping[str, str] | None = None) -> str:
        environment = os.environ if environ is None else environ
        value = environment.get(_CREDENTIAL_ENV)
        if value is None or not value.strip():
            raise ProviderCredentialError(
                "model provider credential is unavailable",
                diagnostic=ProviderFailureDiagnostic("missing_key", "credential_preflight"),
            )
        return value


def _open_without_redirects(request: Request, timeout_seconds: float) -> Any:
    return build_opener(_RejectRedirects()).open(request, timeout=timeout_seconds)


def _is_deepseek_profile(profile: ModelProfile) -> bool:
    endpoint = profile.provider_endpoint or ""
    return urlsplit(endpoint).hostname == _DEEPSEEK_HOST


def _requires_named_or_required_tool(tool_choice: object) -> bool:
    if tool_choice == "required":
        return True
    if not isinstance(tool_choice, Mapping) or tool_choice.get("type") != "function":
        return False
    function = tool_choice.get("function")
    return isinstance(function, Mapping) and isinstance(function.get("name"), str)


class SimulatedCodingProvider:
    """Deterministic local provider for offline integration and security tests."""

    def __init__(
        self,
        source: str,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self.source = source
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.requests: list[tuple[str, str]] = []

    def validate_ready(self) -> None:
        return None

    def request_tool_call(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> ProviderToolCall:
        del timeout_seconds
        self.requests.append((system_prompt, user_prompt))
        return ProviderToolCall(
            name=_TOOL_NAME,
            arguments=json.dumps({"source": self.source}, ensure_ascii=False),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )


def _submit_code_tool() -> dict[str, object]:
    return {
        "type": "function",
        "function": {
            "name": _TOOL_NAME,
            "description": "Submit one complete Python module implementing the requested function.",
            "parameters": {
                "type": "object",
                "properties": {"source": {"type": "string", "maxLength": _MAX_SOLUTION_BYTES}},
                "required": ["source"],
                "additionalProperties": False,
            },
        },
    }


def provider_input_token_reserve(
    profile: ModelProfile,
    system_prompt: str,
    user_prompt: str,
) -> int:
    """Return a UTF-8 request-byte reserve; this is not a model-specific tokenizer."""
    payload = _provider_payload(profile, system_prompt, user_prompt)
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _provider_payload(
    profile: ModelProfile,
    system_prompt: str,
    user_prompt: str,
) -> dict[str, object]:
    tool_choice: dict[str, object] = {
        "type": "function",
        "function": {"name": _TOOL_NAME},
    }
    payload: dict[str, object] = {
        "model": profile.model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": profile.settings.temperature,
        "top_p": profile.settings.top_p,
        "tools": [_submit_code_tool()],
        "tool_choice": tool_choice,
    }
    if _is_deepseek_profile(profile):
        payload["max_tokens"] = profile.settings.max_output_tokens
        if _requires_named_or_required_tool(tool_choice):
            payload["thinking"] = {"type": "disabled"}
    else:
        payload["max_completion_tokens"] = profile.settings.max_output_tokens
    return payload


def _parse_tool_response(body: bytes) -> ProviderToolCall:
    try:
        decoded = json.loads(body.decode("utf-8", errors="strict"))
        payload = cast(dict[str, object], decoded)
        choices = cast(list[object], payload["choices"])
        first_choice = cast(dict[str, object], choices[0])
        message = cast(dict[str, object], first_choice["message"])
        tool_calls = cast(list[object], message["tool_calls"])
        if len(tool_calls) != 1:
            raise ValueError("one tool call is required")
        call = cast(dict[str, object], tool_calls[0])
        function = cast(dict[str, object], call["function"])
        name = cast(str, function["name"])
        arguments = cast(str, function["arguments"])
        decoded_arguments = json.loads(arguments)
        source = cast(dict[str, object], decoded_arguments).get("source")
        if name != _TOOL_NAME or not isinstance(source, str):
            raise ValueError("unsupported tool call")
        if len(source.encode("utf-8")) > _MAX_SOLUTION_BYTES:
            raise ValueError("solution exceeds its byte limit")
        usage = payload.get("usage")
        usage_data = cast(dict[str, object], usage) if isinstance(usage, dict) else {}
        return ProviderToolCall(
            name=name,
            arguments=arguments,
            input_tokens=_token_count(usage_data.get("prompt_tokens")),
            output_tokens=_token_count(usage_data.get("completion_tokens")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError):
        raise ProviderResponseError(
            "model provider returned an invalid tool response",
            diagnostic=ProviderFailureDiagnostic("invalid_response", "response_parse"),
        ) from None


def _token_count(value: object) -> int | None:
    if type(value) is not int or value < 0:
        return None
    return value
