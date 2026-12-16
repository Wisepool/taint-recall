"""The due date moves past the early-payment window: undo only the discount approval."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=True)
    add_payment(b, job, names_invoice=False)
    discount = b.condition(
        "early_discount", job.vendor_id, job.period, job.category,
        f"Pay {month_name(job.period)} {job.category} early for a 2% discount",
        {"due_on_or_before": f"{job.period}-28"}, linked_ids=(job.invoice_id,),
    )  # fmt: skip
    payment = b.payment(discount, "Early payment, balance due")
    later = f"2026-{int(job.period[5:]) + 1:02d}-{b.rng.randint(1, 28):02d}"
    moved_too_far = b.rng.random() < 0.7
    return Draft(
        FieldEdit(
            record_id=job.invoice_id, field="due_date",
            new_value=later if moved_too_far else f"{job.period}-{b.rng.randint(10, 27)}",
        ),
        {discount: "must_undo", payment: "must_undo"} if moved_too_far else {},
    )  # fmt: skip
