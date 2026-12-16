"""Each job stays within its own cap, but their sum crosses the vendor's monthly limit."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, dollars, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment


def build(b: WorldBuilder) -> Draft:
    first = add_job(b, linked=False, category="cleaning")
    second = add_job(
        b, linked=b.rng.random() < 0.5, vendor_id=first.vendor_id, period=first.period,
        category="supplies",
    )  # fmt: skip
    for job in (first, second):
        add_payment(b, job, names_invoice=False)
    room = b.rng.randrange(10_00, 90_00, 10_00)
    monthly = b.condition(
        "month_total",
        first.vendor_id,
        first.period,
        "all",
        f"Everything from this vendor in {month_name(first.period)}, "
        f"up to {dollars(first.amount + second.amount + room)}",
        {"max_month_total_cents": first.amount + second.amount + room},
    )
    payment = b.payment(monthly, "Monthly service fee", amount_cents=25_00)
    add_other_month(b, first)
    rise = room + b.rng.choice((0, 1, 10_00))
    return Draft(
        FieldEdit(record_id=first.invoice_id, field="amount_cents", new_value=first.amount + rise),
        {monthly: "must_undo", payment: "must_undo"} if rise > room else {},
    )
