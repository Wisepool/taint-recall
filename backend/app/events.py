"""Change events: the only ways a source record can change. Input is never coerced."""

import re
import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_CENTS = 10**12
MAX_TEXT = 500
CURRENCIES = frozenset({"USD", "EUR", "INR"})


class InvalidEvent(ValueError):
    """The event is malformed or does not match any record."""


class _Event(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    record_id: str = Field(pattern=r"^[A-Z]{2,4}-[A-Z0-9]{1,12}$")


class FieldEdit(_Event):
    """One field of an invoice or purchase order was corrected."""

    kind: Literal["field_edit"] = "field_edit"
    table: Literal["invoices", "purchase_orders"] = "invoices"
    field: str
    new_value: int | str


class RecordVoid(_Event):
    """An invoice was voided."""

    kind: Literal["record_void"] = "record_void"


class SourcePoisoned(_Event):
    """An email was found to be malicious."""

    kind: Literal["source_poisoned"] = "source_poisoned"


ChangeEvent = Annotated[FieldEdit | RecordVoid | SourcePoisoned, Field(discriminator="kind")]


def _is_cents(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_CENTS


def _is_text(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value.strip())
        and len(value) <= MAX_TEXT
        and value.isprintable()
    )


def _is_period(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", value))


def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


EDITABLE: dict[str, dict[str, Callable[[object], bool]]] = {
    "invoices": {
        "amount_cents": _is_cents,
        "tax_cents": _is_cents,
        "currency": lambda v: isinstance(v, str) and v in CURRENCIES,
        "period": _is_period,
        "category": _is_text,
        "due_date": _is_date,
        "description": _is_text,
    },
    "purchase_orders": {"amount_cents": _is_cents},
}


def apply_event(conn: sqlite3.Connection, event: ChangeEvent) -> int | str:
    """Write the change to its source record and return the previous value."""
    if isinstance(event, FieldEdit):
        table, field, value = event.table, event.field, event.new_value
        check = EDITABLE[table].get(field)
        if check is None:
            raise InvalidEvent(f"{table}.{field} cannot be edited")
        if not check(value):
            raise InvalidEvent(f"invalid value for {table}.{field}")
    elif isinstance(event, RecordVoid):
        table, field, value = "invoices", "status", "void"
    else:
        table, field, value = "emails", "poisoned", 1

    row = conn.execute(f"SELECT {field} FROM {table} WHERE id = ?", (event.record_id,)).fetchone()
    if row is None:
        raise InvalidEvent(f"no {table} record with that id")
    with conn:
        conn.execute(f"UPDATE {table} SET {field} = ? WHERE id = ?", (value, event.record_id))
    return row[0]
