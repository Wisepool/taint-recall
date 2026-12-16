"""One approval pays a batch of invoices. One is corrected: hold that payment only."""

from app.events import FieldEdit
from app.world.builder import CATEGORIES, WorldBuilder
from app.world.scenario import Draft


def build(b: WorldBuilder) -> Draft:
    vendor_id = b.vendor()
    period, category = f"2026-{b.rng.randint(2, 5):02d}", b.rng.choice(CATEGORIES)
    amounts = [b.rng.randrange(300_00, 900_00, 50_00) for _ in range(3)]
    invoices = tuple(b.invoice(vendor_id, period, category, amount) for amount in amounts)
    approval = b.approval(vendor_id, period, category, sum(amounts) + 500_00, linked_ids=invoices)
    batch = f"BAT-{b.rng.randint(1000, 9999)}"
    payments = []
    for invoice, amount in zip(invoices, amounts, strict=True):
        payments.append(
            b.payment(approval, "Monthly batch", invoice_id=invoice, amount_cents=amount)
        )
        b.record(payments[-1])["batch_id"] = batch
    entries = [b.bank_entry(payment) for payment in payments]
    return Draft(
        FieldEdit(
            record_id=invoices[0], field="amount_cents",
            new_value=amounts[0] + b.rng.choice((-100_00, 1, 500_00)),
        ),
        {payments[0]: "must_undo", entries[0]: "must_undo"},
    )  # fmt: skip
