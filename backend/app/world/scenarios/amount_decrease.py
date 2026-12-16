"""The amount falls, so the cap still holds: keep."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    add_payment(b, job, names_invoice=True)
    add_other_month(b, job)
    lower = job.amount - b.rng.randrange(50_00, 400_00, 50_00)
    return Draft(FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=lower))
