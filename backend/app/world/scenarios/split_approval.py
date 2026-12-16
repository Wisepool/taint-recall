"""One order was approved as two lines. Only the line that breaks is undone."""

from app.db.snapshot import canonical_json
from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment, over_cap


def build(b: WorldBuilder) -> Draft:
    first = add_job(b, linked=True)
    second = add_job(
        b, linked=True, vendor_id=first.vendor_id, period=first.period, category=first.category
    )
    b.record(second.approval_id)["linked_ids"] = canonical_json(
        sorted((second.invoice_id, first.approval_id))
    )
    payment = add_payment(b, first, names_invoice=b.rng.random() < 0.5)
    add_payment(b, second, names_invoice=False)
    return Draft(
        FieldEdit(record_id=first.invoice_id, field="amount_cents", new_value=over_cap(b, first)),
        {first.approval_id: "must_undo", payment: "must_undo"},
    )
