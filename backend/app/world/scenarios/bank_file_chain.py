"""Two chains share one bank batch: recall only the corrected invoice's chain."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment, over_cap


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    payment = add_payment(b, job, names_invoice=True)
    entry = b.bank_entry(payment)
    other = add_other_month(b, job)
    second = add_payment(b, other, names_invoice=True)
    b.bank_entry(second)
    batch = f"BAT-{b.rng.randint(1000, 9999)}"
    for payment_id in (payment, second):
        b.record(payment_id)["batch_id"] = batch
    undone = (job.approval_id, payment, entry)
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="amount_cents", new_value=over_cap(b, job)),
        dict.fromkeys(undone, "must_undo"),
    )
