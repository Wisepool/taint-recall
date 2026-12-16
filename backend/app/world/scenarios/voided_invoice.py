"""The invoice is voided: undo everything that rested on it, and nothing else."""

from app.events import RecordVoid
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=b.rng.random() < 0.5)
    payment = add_payment(b, job, names_invoice=b.rng.random() < 0.5)
    budget = b.condition(
        "budget_line", job.vendor_id, job.period, job.category,
        f"Charge to the {month_name(job.period)} {job.category} budget",
        {"category": job.category}, linked_ids=(job.invoice_id,),
    )  # fmt: skip
    transfer = b.payment(budget, "Budget transfer, balance due")
    entry = b.bank_entry(transfer)
    add_other_month(b, job)
    undone = (job.approval_id, payment, budget, transfer, entry)
    return Draft(RecordVoid(record_id=job.invoice_id), dict.fromkeys(undone, "must_undo"))
