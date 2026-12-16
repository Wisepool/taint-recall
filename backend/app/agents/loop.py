"""The bounded tool-use loop every model-driven agent runs in."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm import Client, LLMError, LLMRequest
from app.tools.toolbox import ToolBox, tool_definition

SUBMIT = "submit_answer"
REPEATED = json.dumps(
    {"ok": False, "error": "you already made this exact call; use its result or answer now"}
)


class NoValidAnswer(LLMError):
    """The model never produced an answer that fits the schema."""


@dataclass(frozen=True)
class ToolUse:
    """One tool call, kept for the timeline and for checking cited evidence."""

    name: str
    arguments: str
    result: str


@dataclass(frozen=True)
class AgentResult[T: BaseModel]:
    """A valid answer and how it was reached."""

    answer: T
    model: str
    tool_uses: tuple[ToolUse, ...]


def run_agent[T: BaseModel](
    client: Client,
    model: str,
    system: str,
    task: str,
    toolbox: ToolBox | None,
    answer_type: type[T],
    *,
    max_tool_calls: int = 8,
    extra: dict[str, Any] | None = None,
) -> AgentResult[T]:
    """Let the model use tools until it submits a valid answer.

    Without a toolbox the model answers directly. After a reply that isn't a valid answer, or once the tool calls run out, tools are withdrawn and
    the answer is requested in an enforced JSON format. Two failed attempts raise NoValidAnswer.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": task},
    ]
    submit_tool = tool_definition(SUBMIT, answer_type)
    answer_format = {
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": SUBMIT, "schema": answer_type.model_json_schema()},
        }
    }
    uses: list[ToolUse] = []
    failures = 0
    while failures < 2:
        final = toolbox is None or failures > 0 or len(uses) >= max_tool_calls
        response = client.complete(
            LLMRequest(
                model=model,
                messages=tuple(messages),
                tools=() if final else (*toolbox.definitions(), submit_tool),
                extra={**(extra or {}), **(answer_format if final else {})},
            )
        )
        messages.append(response.message)
        if not response.tool_calls:
            answer, problem = _parse(answer_type, response.text)
            if answer is not None:
                return AgentResult(answer, model, tuple(uses))
            failures += 1
            messages.append(
                {"role": "user", "content": f"Give your final answer as JSON only. {problem}"}
            )
            continue
        failed = False
        for call in response.tool_calls:
            if call.name == SUBMIT:
                answer, problem = _parse(answer_type, call.arguments)
                if answer is not None:
                    return AgentResult(answer, model, tuple(uses))
                failed = True
                result = json.dumps({"ok": False, "error": problem})
            elif toolbox is None or final or len(uses) >= max_tool_calls:
                failed = failed or final
                result = json.dumps({"ok": False, "error": "no tool calls left; answer now"})
            else:
                repeated = any((u.name, u.arguments) == (call.name, call.arguments) for u in uses)
                result = REPEATED if repeated else toolbox.call(call.name, call.arguments)
                uses.append(ToolUse(call.name, call.arguments, result))
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        failures += failed
    raise NoValidAnswer(f"{model} gave no valid answer")


def run_cascade[T: BaseModel](
    run: Callable[[str], AgentResult[T]],
    fast: str,
    strong: str,
    is_unsure: Callable[[T], bool],
) -> tuple[AgentResult[T], bool]:
    """Try the fast model, then the strong one if it was unsure or gave no valid answer.

    Returns the result and whether the strong model was used.
    """
    has_strong = strong not in ("", fast)
    try:
        result = run(fast)
    except NoValidAnswer:
        if not has_strong:
            raise
        return run(strong), True
    if has_strong and is_unsure(result.answer):
        return run(strong), True
    return result, False


def _parse[T: BaseModel](answer_type: type[T], text: str) -> tuple[T | None, str]:
    try:
        return answer_type.model_validate_json(text), ""
    except ValidationError as error:
        first = error.errors()[0]
        return None, f"{'.'.join(map(str, first['loc'])) or 'answer'}: {first['msg']}"
