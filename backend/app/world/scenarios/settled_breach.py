"""The cap breaks after the money left: nothing can be undone, so escalate."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment, over_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    payment = add_payment(b, job, names_invoice=True, settled=True)
    b.record(job.invoice_id)["status"] = "paid"
    add_other_month(b, job)
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=over_cap(b, job)),
        {job.approval_id: "should_escalate", payment: "should_escalate"},
    )
