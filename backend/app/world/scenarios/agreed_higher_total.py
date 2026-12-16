"""A person already agreed to a higher total after the approval: keep it up to that total."""

from app.db.snapshot import canonical_json
from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    payment = add_payment(b, job, names_invoice=False)
    agreed = job.cap + b.rng.randrange(100_00, 500_00, 50_00)
    approval = b.record(job.approval_id)
    approval["conditions_json"] = canonical_json(
        {"max_total_cents": job.cap, "reconfirmed_total_cents": agreed}
    )
    approval["reconfirmed_at"] = f"{job.period}-20T09:00:00Z"
    over = b.rng.choice((-50_00, 0, 1))
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=agreed + over),
        {job.approval_id: "must_undo", payment: "must_undo"} if over > 0 else {},
    )
