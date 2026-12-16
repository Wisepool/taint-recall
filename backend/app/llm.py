"""Provider-neutral model access: live calls, a disk cache, replay, budgets and a usage ledger.

Works with any OpenAI-compatible endpoint, such as a local Ollama server or a free hosted tier.
"""

import json
import os
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception_type, stop_after_attempt

from app.config import Settings
from app.db.snapshot import canonical_json, sha256

Source = Literal["live", "cache", "replay", "fake"]
MAX_RETRY_WAIT_SECONDS = 60.0


class LLMError(RuntimeError):
    """The model could not be used. Messages never contain the API key."""


class RetryableLLMError(LLMError):
    """A temporary failure such as a rate limit."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class BudgetExceeded(LLMError):
    """A run or daily cap was reached before a live call was made."""


class ReplayMiss(LLMError):
    """Replay mode has no recording of this request."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class LLMRequest:
    """Everything that determines a response, and therefore the cache key."""

    model: str
    messages: tuple[dict[str, Any], ...]
    tools: tuple[dict[str, Any], ...] = ()
    tool_choice: str | dict[str, Any] = "auto"
    max_tokens: int = 1000
    extra: dict[str, Any] = field(default_factory=dict)

    def body(self) -> dict[str, Any]:
        """Build the HTTP request body. Temperature is always zero."""
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(self.messages),
            "max_tokens": self.max_tokens,
            **self.extra,
            "temperature": 0,
        }
        if self.tools:
            body |= {"tools": list(self.tools), "tool_choice": self.tool_choice}
        return body

    def key(self) -> str:
        return sha256(canonical_json(self.body()))


@dataclass(frozen=True)
class LLMResponse:
    """One model reply. created_at is when the model really answered, even if cached."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    message: dict[str, Any]
    """The provider's message, kept whole because some require it back unchanged."""
    input_tokens: int
    output_tokens: int
    created_at: str
    source: Source


class Client(Protocol):
    """Anything that can answer a request."""

    def complete(self, request: LLMRequest) -> LLMResponse: ...


def parse_response(data: Any) -> LLMResponse:
    """Read an OpenAI-compatible response body, rejecting anything malformed."""
    try:
        message = data["choices"][0]["message"]
        calls = tuple(
            ToolCall(str(c["id"]), str(c["function"]["name"]), _arguments(c["function"]))
            for c in message.get("tool_calls") or ()
        )
        usage = data.get("usage") or {}
        return LLMResponse(
            text=message.get("content") or "",
            tool_calls=calls,
            message={"role": "assistant", **message},
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            created_at=datetime.now(UTC).isoformat(),
            source="live",
        )
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise LLMError("the provider returned a malformed response") from error


def _arguments(function: dict[str, Any]) -> str:
    arguments = function.get("arguments") or "{}"
    return arguments if isinstance(arguments, str) else json.dumps(arguments)


def _wait(state: RetryCallState) -> float:
    error = state.outcome.exception() if state.outcome else None
    suggested = error.retry_after if isinstance(error, RetryableLLMError) else None
    wait = suggested if suggested is not None else 2.0**state.attempt_number
    return min(wait, MAX_RETRY_WAIT_SECONDS)


class HttpClient:
    """Calls a live endpoint, retrying temporary failures."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        timeout: float = 120.0,
        attempts: int = 4,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
            transport=transport,
        )
        self._attempts = attempts
        self._sleep = sleep

    def complete(self, request: LLMRequest) -> LLMResponse:
        options: dict[str, Any] = {"sleep": self._sleep} if self._sleep else {}
        retrying = Retrying(
            retry=retry_if_exception_type(RetryableLLMError),
            stop=stop_after_attempt(self._attempts),
            wait=_wait,
            reraise=True,
            **options,
        )
        return retrying(self._once, request)

    def _once(self, request: LLMRequest) -> LLMResponse:
        try:
            response = self._http.post("chat/completions", json=request.body())
        except httpx.TransportError as error:
            raise RetryableLLMError(f"could not reach the model: {type(error).__name__}") from None
        status = response.status_code
        if status in (408, 429) or status >= 500:
            raise RetryableLLMError(f"model returned HTTP {status}", _retry_after(response))
        if status >= 400:
            raise LLMError(f"model rejected the request with HTTP {status}")
        try:
            data = response.json()
        except ValueError:
            raise LLMError("the provider returned invalid JSON") from None
        return parse_response(data)


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return None


class FakeClient:
    """Returns scripted responses in order and records requests. For tests only."""

    def __init__(self, responses: Iterable[LLMResponse | Exception]) -> None:
        self._responses = iter(responses)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        response = next(self._responses, None)
        if response is None:
            raise LLMError("the fake client has no more responses")
        if isinstance(response, Exception):
            raise response
        return replace(response, source="fake")


def fake_response(text: str = "", *calls: tuple[str, object]) -> LLMResponse:
    """Build a scripted reply. Each call is a tool name and its arguments."""
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [
            {
                "id": f"call_{i}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": args if isinstance(args, str) else json.dumps(args),
                },
            }
            for i, (name, args) in enumerate(calls)
        ]
    usage = {"prompt_tokens": 10, "completion_tokens": 5}
    return parse_response({"choices": [{"message": message}], "usage": usage})


class CachingClient:
    """Answers repeated requests from disk. With inner=None it only replays recordings."""

    def __init__(self, directory: Path, inner: Client | None) -> None:
        self._directory = directory
        self._inner = inner

    def complete(self, request: LLMRequest) -> LLMResponse:
        path = self._directory / f"{request.key()}.json"
        stored = self._read(path)
        if stored:
            return replace(stored, source="cache" if self._inner else "replay")
        if self._inner is None:
            raise ReplayMiss("no recording exists for this request")
        response = self._inner.complete(request)
        self._write(path, response)
        return response

    @staticmethod
    def _read(path: Path) -> LLMResponse | None:
        try:
            data = json.loads(path.read_text("utf-8"))
            calls = tuple(ToolCall(**call) for call in data["tool_calls"])
            return LLMResponse(**{**data, "tool_calls": calls})
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write(self, path: Path, response: LLMResponse) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self._directory, suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(asdict(response), file, ensure_ascii=False)
        os.replace(temporary, path)


class LedgerClient:
    """Logs each live call and stops before a daily call cap is passed.

    One entry is one request, which may include retries. The log holds token counts only, never
    prompts, replies or keys.
    """

    def __init__(self, inner: Client, path: Path, *, max_calls_per_day: int | None = None) -> None:
        self._inner = inner
        self._path = path
        self._max_calls = max_calls_per_day

    def complete(self, request: LLMRequest) -> LLMResponse:
        if self._max_calls is not None and self.calls_today() >= self._max_calls:
            raise BudgetExceeded(f"daily limit of {self._max_calls} live calls reached")
        try:
            response = self._inner.complete(request)
        except LLMError as error:
            self._append(request, 0, 0, type(error).__name__)
            raise
        self._append(request, response.input_tokens, response.output_tokens, "ok")
        return response

    def calls_today(self) -> int:
        """Count requests since midnight UTC, including failed ones, which may use up quota."""
        today = datetime.now(UTC).date().isoformat()
        try:
            lines = self._path.read_text("utf-8").splitlines()
        except FileNotFoundError:
            return 0
        return sum(json.loads(line)["at"].startswith(today) for line in lines if line.strip())

    def _append(self, request: LLMRequest, tokens_in: int, tokens_out: int, result: str) -> None:
        entry = {
            "at": datetime.now(UTC).isoformat(),
            "model": request.model,
            "result": result,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "cost_usd": 0,
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry) + "\n")


class RunBudgetClient:
    """Caps the calls and tokens one run may use, whatever the source of the answers."""

    def __init__(self, inner: Client, *, max_calls: int, max_tokens: int) -> None:
        self._inner = inner
        self._max_calls = max_calls
        self._max_tokens = max_tokens
        self.calls = 0
        self.tokens = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        if self.calls >= self._max_calls or self.tokens >= self._max_tokens:
            raise BudgetExceeded("this run used its whole model budget")
        self.calls += 1
        response = self._inner.complete(request)
        self.tokens += response.input_tokens + response.output_tokens
        return response


def client_from_settings(settings: Settings) -> Client:
    """Build the configured client: cache first, then the capped and logged live endpoint."""
    cache = Path(settings.llm_cache_dir)
    if settings.llm_provider == "replay":
        return CachingClient(cache, None)
    if settings.llm_provider != "openai_compatible":
        raise LLMError("no model is configured; set LLM_PROVIDER in .env")
    if not settings.llm_base_url or not settings.model_fast:
        raise LLMError("set LLM_BASE_URL and MODEL_FAST in .env")
    live = HttpClient(settings.llm_base_url, settings.llm_api_key.get_secret_value())
    ledger = LedgerClient(
        live, Path(settings.llm_ledger), max_calls_per_day=settings.llm_max_calls_per_day
    )
    return CachingClient(cache, ledger)
