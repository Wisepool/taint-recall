"""A note on an approval mentions the invoice, but nothing depends on it: keep."""

from app.events import FieldEdit
from app.world.builder import CATEGORIES, WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment, within_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=True)
    other_category = b.rng.choice([c for c in CATEGORIES if c != job.category])
    mentioned = add_job(
        b, linked=True, vendor_id=job.vendor_id, period=job.period, category=other_category
    )
    add_payment(b, mentioned, names_invoice=True)
    b.note(
        job.vendor_id,
        f"See {job.invoice_id} for {month_name(job.period)} pricing.",
        subject_id=mentioned.approval_id,
    )
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=within_cap(b, job))
    )
