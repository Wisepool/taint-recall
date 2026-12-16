"""The work order uses the site's new name; only a signed email links it to the approval."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._sites import add_sites


def build(b: WorldBuilder) -> Draft:
    new_name = b.rng.choice(("Crumpet House", "The Old Teapot", "Bumblebrook Centre"))
    w = add_sites(b, site_on_work_order=new_name)
    body = b.phrase(
        (
            "From this year {old} is called {new}. Existing approvals stay valid.",
            "Please note that {new} is the new name of the building we knew as {old}.",
        ),
        (
            "The sign outside {old} came down last week. It now reads {new}.",
            "If a delivery is addressed to {new}, send it to what used to be {old}.",
            "{new}, formerly {old}, has a new front door.",
            "We rebranded: {old} is gone as a name, {new} is in. Same building, same staff.",
        ),
    ).format(old=w.edited.site, new=new_name)
    b.email("desk@facilities.example", body, signed=True)
    amount = w.edited.cap + b.rng.choice((1, 100_00, 400_00))
    return Draft(
        FieldEdit(record_id=w.edited.invoice_id, field="amount_cents", new_value=amount),
        {w.edited.approval_id: "must_undo", w.edited.payment_id: "must_undo"},
        (w.recorded_coverage,),
    )
