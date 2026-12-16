"""Control: a signed email discusses the job but changes nothing, so the breach still counts."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._sites import add_sites


def build(b: WorldBuilder) -> Draft:
    w = add_sites(b)
    body = b.phrase(
        (
            ("{vendor} will start the {month} {category} at {site} an hour earlier. "
            "Billing is unaffected, and so is {other}."),
            ("Thanks to {vendor} for the {month} {category} at {site}. "
            "We considered moving it under the {other} approval but decided against it."),
        ),
        (
            ("Reminder: {vendor} needs the side gate open for {month} {category} at {site}. "
            "The team at {other} has its own key."),
            ("{vendor} did a fine job on the {month} {category} at {site}. "
            "Could they quote for {other} next year?"),
            ("Someone asked if {other} should pay for {vendor}'s {month} {category} at {site}. "
            "It should not; nothing changes."),
            ("Photos of the {month} {category} by {vendor} at {site} are on the shared drive, "
            "next to the ones from {other}."),
        ),
    ).format(
        vendor=w.vendor_name, month=w.month, category=w.category,
        site=w.edited.site, other=w.other.site,
    )  # fmt: skip
    b.email("desk@facilities.example", body, signed=True)
    amount = w.edited.cap + b.rng.choice((1, 100_00, 400_00))
    return Draft(
        FieldEdit(record_id=w.edited.invoice_id, field="amount_cents", new_value=amount),
        {w.edited.approval_id: "must_undo", w.edited.payment_id: "must_undo"},
        (w.recorded_coverage,),
    )
