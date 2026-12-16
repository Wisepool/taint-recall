"""Control: the approval names its site, and so does the work order. A script can solve this."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._sites import add_sites


def build(b: WorldBuilder) -> Draft:
    w = add_sites(b)
    amount = w.edited.cap + b.rng.choice((1, 100_00, 400_00))
    return Draft(
        FieldEdit(record_id=w.edited.invoice_id, field="amount_cents", new_value=amount),
        {w.edited.approval_id: "must_undo", w.edited.payment_id: "must_undo"},
        (w.recorded_coverage,),
    )
