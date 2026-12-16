"""A vendor with almost the same name has a lower cap for the same work: keep it."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment, within_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    add_payment(b, job, names_invoice=False)
    name = str(b.record(job.vendor_id)["name"])
    twin = b.vendor(name.replace(" ", "s ", 1))
    tight = b.approval(twin, job.period, job.category, job.amount)
    b.payment(tight, "Balance due")
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=within_cap(b, job))
    )
