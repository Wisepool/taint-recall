"""Read-only tools for agents. Bad input returns an error the model can read; it never raises."""

import json
import re
import sqlite3
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rank_bm25 import BM25Plus

from app.db.models import RECORD_TABLES
from app.events import MAX_CENTS

MAX_RESULT_CHARS = 6000
_WORD = re.compile(r"[a-z0-9]+")


class _Args(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class GetRecord(_Args):
    """Read one record by its exact id, for example INV-1234, APR-1234 or EM-1234."""

    record_id: str = Field(max_length=40)


class SearchRecords(_Args):
    """Find records by words: a site, vendor name or topic. Covers emails, notes and all else."""

    query: str = Field(min_length=1, max_length=200)
    table: Literal[RECORD_TABLES] | None = None  # type: ignore[valid-type]


class ListRelated(_Args):
    """List records that name this id, and records this one names, including provenance links."""

    record_id: str = Field(max_length=40)


class SumInScope(_Args):
    """List and total a vendor's live invoices for one period and category, with each job's site."""

    vendor_id: str = Field(max_length=40)
    period: str = Field(max_length=7, description="YYYY-MM")
    category: str = Field(max_length=100)


class EvaluateCondition(_Args):
    """Exact arithmetic: add the amounts, then test the total against a limit. All in cents."""

    amounts_cents: list[int] = Field(min_length=1, max_length=50)
    operator: Literal["<=", "<", "==", ">=", ">"] = "<="
    limit_cents: int


class ToolError(ValueError):
    """A problem to report back to the model."""


def evaluate_condition(args: EvaluateCondition) -> dict[str, Any]:
    """Pure function, so the Verifier can recompute any check an agent cites."""
    numbers = [*args.amounts_cents, args.limit_cents]
    if any(not 0 <= n <= MAX_CENTS for n in numbers):
        raise ToolError("amounts must be between 0 and 10^12 cents")
    total = sum(args.amounts_cents)
    holds = {
        "<=": total <= args.limit_cents,
        "<": total < args.limit_cents,
        "==": total == args.limit_cents,
        ">=": total >= args.limit_cents,
        ">": total > args.limit_cents,
    }[args.operator]
    return {
        "total_cents": total,
        "operator": args.operator,
        "limit_cents": args.limit_cents,
        "holds": holds,
    }


class ToolBox:
    """The only access agents have to the database. Writes are blocked by SQLite itself."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._tools: dict[str, tuple[type[_Args], Callable[[Any], Any]]] = {
            "get_record": (GetRecord, self._get_record),
            "search_records": (SearchRecords, self._search_records),
            "list_related": (ListRelated, self._list_related),
            "sum_in_scope": (SumInScope, self._sum_in_scope),
            "evaluate_condition": (EvaluateCondition, evaluate_condition),
        }

    def definitions(self) -> list[dict[str, Any]]:
        """Describe the tools in the OpenAI-compatible format."""
        return [tool_definition(name, args_type) for name, (args_type, _) in self._tools.items()]

    def call(self, name: str, arguments: str) -> str:
        """Run a tool with JSON arguments and return JSON."""
        if name not in self._tools:
            return _error(f"unknown tool; choose one of {sorted(self._tools)}")
        args_type, function = self._tools[name]
        try:
            args = args_type.model_validate_json(arguments or "{}")
        except ValidationError as error:
            problems = [
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}"
                for e in error.errors()[:3]
            ]
            return _error("; ".join(problems))
        self._conn.execute("PRAGMA query_only = ON")
        try:
            result = json.dumps({"ok": True, "data": function(args)}, ensure_ascii=False)
        except ToolError as error:
            return _error(str(error))
        except (sqlite3.Error, UnicodeError):
            return _error("the lookup failed; check the arguments")
        finally:
            self._conn.execute("PRAGMA query_only = OFF")
        if len(result) > MAX_RESULT_CHARS:
            return _error("too many results; ask for something narrower")
        return result

    def _records(self, table: str | None = None) -> dict[str, dict[str, Any]]:
        tables = (table,) if table else RECORD_TABLES
        return {
            row["id"]: {"table": name, **dict(row)}
            for name in tables
            for row in self._conn.execute(f"SELECT * FROM {name} ORDER BY id")
        }

    def _get_record(self, args: GetRecord) -> dict[str, Any]:
        record = self._records().get(args.record_id)
        if record is None:
            raise ToolError("no record has that id")
        return record

    def _search_records(self, args: SearchRecords) -> list[dict[str, Any]]:
        records = list(self._records(args.table).values())
        wanted = _words(args.query)
        documents = [_words(_text(r)) for r in records]
        if not wanted or not any(documents):
            return []
        scores = BM25Plus(documents).get_scores(wanted)
        ranked = sorted(zip(scores, records, documents, strict=True), key=lambda x: -x[0])
        return [r for _, r, words in ranked if set(wanted) & set(words)][:8]

    def _list_related(self, args: ListRelated) -> list[dict[str, Any]]:
        records = self._records()
        if args.record_id not in records:
            raise ToolError("no record has that id")
        own_text = _text(records[args.record_id])
        return [
            record
            for other_id, record in records.items()
            if other_id != args.record_id
            and record["table"] != "vendors"
            and (_names(_text(record), args.record_id) or _names(own_text, other_id))
        ]

    def _sum_in_scope(self, args: SumInScope) -> dict[str, Any]:
        rows = self._conn.execute(
            "SELECT i.id, i.amount_cents, i.currency, w.site FROM invoices i "
            "LEFT JOIN work_orders w ON w.id = i.work_order_id WHERE i.status <> 'void' "
            "AND i.vendor_id = ? AND i.period = ? AND i.category = ? ORDER BY i.id",
            (args.vendor_id, args.period, args.category),
        ).fetchall()
        if len({r["currency"] for r in rows}) > 1:
            raise ToolError("invoices use different currencies, so they cannot be added")
        return {
            "total_cents": sum(r["amount_cents"] for r in rows),
            "invoices": [dict(r) for r in rows],
        }


def tool_definition(name: str, args_type: type[BaseModel]) -> dict[str, Any]:
    """Build one OpenAI-compatible tool definition from a Pydantic model."""
    schema = args_type.model_json_schema()
    description = schema.pop("description", "")
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": schema},
    }


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _text(record: dict[str, Any]) -> str:
    return " ".join(str(value) for value in record.values())


def _names(text: str, record_id: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(record_id)}(?![\w-])", text) is not None
