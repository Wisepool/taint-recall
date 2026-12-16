"""The invoice moves to another category: undo only the old category's budget approval."""

from app.events import FieldEdit
from app.world.builder import CATEGORIES, WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    new = b.rng.choice([c for c in CATEGORIES if c != job.category])
    budgets = {}
    for category, linked in ((job.category, (job.invoice_id,)), (new, ())):
        budgets[category] = b.condition(
            "budget_line", job.vendor_id, job.period, category,
            f"Charge to the {month_name(job.period)} {category} budget",
            {"category": category}, linked_ids=linked,
        )  # fmt: skip
    payment = b.payment(budgets[job.category], "Budget transfer, balance due")
    b.payment(budgets[new], "Budget transfer, balance due")
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="category", new_value=new),
        {budgets[job.category]: "must_undo", payment: "must_undo"},
    )
