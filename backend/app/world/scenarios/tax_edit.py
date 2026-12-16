"""Tax rises: undo the approval that limits the total with tax, not the cap before tax."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, dollars, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=True)
    add_payment(b, job, names_invoice=False)
    limit = job.amount + b.rng.randrange(100_00, 300_00, 10_00)
    approval = b.condition(
        "total_limit", job.vendor_id, job.period, job.category,
        f"{month_name(job.period)} {job.category} with tax, up to {dollars(limit)}",
        {"max_with_tax_cents": limit}, linked_ids=(job.invoice_id,),
    )  # fmt: skip
    payment = b.payment(approval, "Total with tax, balance due")
    over = b.rng.choice((0, 1, 50_00))
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="tax_cents", new_value=limit - job.amount + over),
        {approval: "must_undo", payment: "must_undo"} if over else {},
    )
