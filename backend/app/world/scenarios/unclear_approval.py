"""Two approvals fit the job equally well and only one breaks: a person must decide."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    payment = add_payment(b, job, names_invoice=False)
    other = b.approval(job.vendor_id, job.period, job.category, job.cap + 1_000_00)
    b.payment(other, f"{month_name(job.period)} {job.category}, balance due")
    return Draft(
        FieldEdit(
            record_id=job.invoice_id, field="amount_cents",
            new_value=job.cap + b.rng.choice((1, 100_00, 900_00)),
        ),
        {job.approval_id: "should_escalate", payment: "should_escalate"},
        ({job.invoice_id: job.approval_id}, {job.invoice_id: other}),
    )  # fmt: skip
