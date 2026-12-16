"""The same vendor's approval for another month has a lower cap. It never applied."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment, within_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    add_payment(b, job, names_invoice=False)
    period = f"2026-{int(job.period[5:]) + 1:02d}"
    tight = b.approval(job.vendor_id, period, job.category, job.amount)
    b.payment(tight, "Next month, balance due")
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=within_cap(b, job))
    )
