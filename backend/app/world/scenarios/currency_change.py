"""The invoice currency changes: undo only the approval that fixed an exchange rate."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder, month_name
from app.world.scenario import Draft
from app.world.scenarios._common import add_job, add_other_month, add_payment


def build(b: WorldBuilder) -> Draft:
    job = add_job(b, linked=False)
    invoice = b.record(job.invoice_id)
    invoice["currency"] = b.record(job.approval_id)["currency"] = "EUR"
    rate = b.condition(
        "fx_rate", job.vendor_id, job.period, job.category,
        f"Fixed EUR to USD rate for {month_name(job.period)} {job.category}",
        {"currency": "EUR"}, linked_ids=(job.invoice_id,),
    )  # fmt: skip
    payment = b.payment(rate, "Converted at the fixed rate, balance due")
    covered = add_payment(b, job, names_invoice=False)
    add_other_month(b, job)
    return Draft(
        FieldEdit(record_id=job.invoice_id, field="currency", new_value="USD"),
        {
            rate: "must_undo", payment: "must_undo",
            job.approval_id: "must_undo", covered: "must_undo",
        },
    )  # fmt: skip
