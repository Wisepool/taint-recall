"""The approval caps the invoice without naming it: undo when the cap breaks.

Half the variants have a payment that names the invoice, which gives link-following a path.
"""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment, over_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    payment = add_payment(b, job, names_invoice=b.rng.random() < 0.5)
    add_other_month(b, job)
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=over_cap(b, job)),
        {job.approval_id: "must_undo", payment: "must_undo"},
    )
