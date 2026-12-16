"""The purchase order drops below the invoice: undo the approval that matched them."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    add_payment(b, job, names_invoice=False)
    order = b.purchase_order(job.vendor_id, job.period, job.category, job.amount + 50_00)
    b.record(job.invoice_id)["po_id"] = order
    match = b.condition(
        "three_way_match", job.vendor_id, job.period, job.category,
        f"Order, delivery and invoice agree for {month_name(job.period)} {job.category}",
        {"po_id": order}, linked_ids=(job.invoice_id, order),
    )  # fmt: skip
    payment = b.payment(match, "Matched order, balance due")
    cut = b.rng.choice((0, 1, 200_00))
    return Draft(
        FieldEdit(
            record_id=order, table="purchase_orders", field="amount_cents",
            new_value=job.amount - cut,
        ),
        {match: "must_undo", payment: "must_undo"} if cut else {},
    )  # fmt: skip
