"""Only the wording of the invoice description changes: keep everything."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    add_payment(b, job, names_invoice=True)
    add_other_month(b, job)
    month = month_name(job.period)
    wording = b.rng.choice(
        (f"{job.category.capitalize()} service, {month}", f"{month} {job.category} services")
    )
    return Draft(FieldEdit(record_id=job.invoice_id, field="description", new_value=wording))
