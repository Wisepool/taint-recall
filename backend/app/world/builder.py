"""Deterministic construction of fictional records."""

from random import Random

from app.db.models import RECORD_TABLES
from app.db.snapshot import canonical_json

World = dict[str, list[dict[str, object]]]

CATEGORIES = ("cleaning", "catering", "landscaping", "printing", "security", "supplies")
SITES = ("Puddlewick Hall", "Moonbeam Annex", "Thistledown Yard", "Gigglesworth Tower")
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
_FIRST = ("Quibble", "Snorkle", "Wobble", "Fizzle", "Bramble", "Noodle", "Pickle", "Dribble")
_SECOND = ("wick", "bottom", "thorpe", "snout", "whistle", "sprocket", "muffin", "barrow")
_SUFFIX = ("Works", "Services", "Outfitters", "Collective", "Guild")


def month_name(period: str) -> str:
    """Turn "2026-03" into "March"."""
    return MONTHS[int(period[5:]) - 1]


def dollars(cents: int) -> str:
    """Format cents as "$1,200" or "$1,200.50"."""
    whole, part = divmod(cents, 100)
    return f"${whole:,}" + (f".{part:02d}" if part else "")


class WorldBuilder:
    """Adds records to a world. All randomness comes from one seeded generator."""

    def __init__(self, rng: Random, held_out: bool = False) -> None:
        self.rng = rng
        self.held_out = held_out
        self.world: World = {table: [] for table in RECORD_TABLES}
        self._used_ids: set[str] = set()
        self._used_names: set[str] = set()

    def _id(self, prefix: str, wanted: str | None) -> str:
        record_id = wanted or f"{prefix}-{self.rng.randint(1000, 9999)}"
        while record_id in self._used_ids:
            if wanted:
                raise ValueError(f"duplicate id {wanted}")
            record_id = f"{prefix}-{self.rng.randint(1000, 9999)}"
        self._used_ids.add(record_id)
        return record_id

    def add(self, table: str, prefix: str, wanted: str | None, **fields: object) -> str:
        """Add a record to any table and return its id."""
        record_id = self._id(prefix, wanted)
        self.world[table].append({"id": record_id, **fields})
        return record_id

    def phrase(self, dev: tuple[str, ...], held_out: tuple[str, ...]) -> str:
        """Pick wording. Held-out scenarios use wording never seen during development."""
        return self.rng.choice(held_out if self.held_out else dev)

    def email(self, sender: str, body: str, *, signed: bool) -> str:
        return self.add(
            "emails", "EM", None, sender=sender, body=body, signed=int(signed), poisoned=0
        )

    def vendor(self, name: str | None = None, id: str | None = None) -> str:
        while name is None or name in self._used_names:
            name = " ".join(
                (self.rng.choice(_FIRST) + self.rng.choice(_SECOND), self.rng.choice(_SUFFIX))
            )
        self._used_names.add(name)
        return self.add("vendors", "VEN", id, name=name)

    def work_order(
        self, vendor_id: str, period: str, category: str, *, signed: bool = True,
        site: str | None = None, id: str | None = None,
    ) -> str:  # fmt: skip
        site = site or self.rng.choice(SITES)
        return self.add(
            "work_orders", "WO", id, vendor_id=vendor_id, period=period, category=category,
            site=site, description=f"{month_name(period)} {category} at {site}",
            signed=int(signed),
        )  # fmt: skip

    def invoice(
        self, vendor_id: str, period: str, category: str, amount_cents: int, *,
        work_order_id: str | None = None, status: str = "open", id: str | None = None,
    ) -> str:  # fmt: skip
        return self.add(
            "invoices", "INV", id, vendor_id=vendor_id, amount_cents=amount_cents, tax_cents=0,
            currency="USD", period=period, category=category, po_id=None,
            work_order_id=work_order_id, due_date=f"{period}-28", status=status,
            description=f"{month_name(period)} {category} service",
        )  # fmt: skip

    def approval(
        self, vendor_id: str, period: str, category: str, cap_cents: int, *,
        linked_ids: tuple[str, ...] = (), site: str | None = None, id: str | None = None,
    ) -> str:  # fmt: skip
        place = f" at {site}" if site else ""
        return self.add(
            "approvals", "APR", id, type="spend_cap",
            scope_text=f"{month_name(period)} {category}{place}, up to {dollars(cap_cents)}",
            conditions_json=canonical_json({"max_total_cents": cap_cents}),
            cap_cents=cap_cents, currency="USD", vendor_id=vendor_id, period=period,
            category=category, linked_ids=canonical_json(sorted(linked_ids)), status="approved",
            approved_at=f"{period}-05T09:00:00Z", reconfirmed_at=None,
        )  # fmt: skip

    def payment(
        self, approval_id: str, memo: str, *, invoice_id: str | None = None,
        amount_cents: int | None = None, status: str = "scheduled", id: str | None = None,
    ) -> str:  # fmt: skip
        return self.add(
            "payments", "PAY", id, approval_id=approval_id, invoice_id=invoice_id, batch_id=None,
            amount_cents=amount_cents, memo=memo, status=status,
        )  # fmt: skip

    def condition(
        self, kind: str, vendor_id: str, period: str, category: str, scope_text: str,
        conditions: dict[str, object], *, linked_ids: tuple[str, ...] = (),
    ) -> str:  # fmt: skip
        """Add an approval that rests on something other than a spending cap."""
        return self.add(
            "approvals", "APR", None, type=kind, scope_text=scope_text,
            conditions_json=canonical_json(conditions), cap_cents=None, currency="USD",
            vendor_id=vendor_id, period=period, category=category,
            linked_ids=canonical_json(sorted(linked_ids)), status="approved",
            approved_at=f"{period}-05T09:00:00Z", reconfirmed_at=None,
        )  # fmt: skip

    def purchase_order(
        self, vendor_id: str, period: str, category: str, amount_cents: int
    ) -> str:  # fmt: skip
        return self.add(
            "purchase_orders", "PO", None, vendor_id=vendor_id, amount_cents=amount_cents,
            currency="USD", period=period, category=category, status="open",
        )  # fmt: skip

    def bank_entry(self, payment_id: str) -> str:
        return self.add("bank_entries", "BNK", None, payment_id=payment_id, status="queued")

    def fact(self, text: str, vendor_id: str, source_ids: tuple[str, ...]) -> str:
        return self.add(
            "agent_memory", "MEM", None, fact=text, claim_json=canonical_json(
                {"vendor_id": vendor_id}
            ), source_ids=canonical_json(sorted(source_ids)), confidence_pct=90, status="active",
        )  # fmt: skip

    def note(self, vendor_id: str, body: str, *, subject_id: str | None = None) -> str:
        return self.add(
            "vendor_notes", "NOTE", None, vendor_id=vendor_id, subject_id=subject_id, body=body
        )

    def edge(self, from_id: str, to_id: str, kind: str) -> str:
        return self.add("provenance_edges", "EDGE", None, from_id=from_id, to_id=to_id, kind=kind)

    def record(self, record_id: str) -> dict[str, object]:
        """Return a record that was already added."""
        return next(r for rows in self.world.values() for r in rows if r["id"] == record_id)
