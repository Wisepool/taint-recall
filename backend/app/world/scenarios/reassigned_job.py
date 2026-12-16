"""A signed email moves the job to another approval, so that approval's cap is the one to test."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._reassign import reassignment_text
from app.world.scenarios._sites import add_sites


def build(b: WorldBuilder) -> Draft:
    w = add_sites(b, other_headroom=3_000_00)
    b.email("desk@facilities.example", reassignment_text(b, w), signed=True)
    room = w.other.cap - w.other.amount
    breaks_new_cap = b.rng.random() < 0.5
    amount = room + b.rng.choice((1, 100_00)) if breaks_new_cap else w.edited.cap + 100_00
    interventions = (
        {w.other.approval_id: "must_undo", w.other.payment_id: "must_undo"}
        if breaks_new_cap
        else {}
    )
    coverage = {
        w.edited.invoice_id: w.other.approval_id,
        w.other.invoice_id: w.other.approval_id,
    }
    return Draft(
        FieldEdit(record_id=w.edited.invoice_id, field="amount_cents", new_value=amount),
        interventions,
        (coverage,),
    )
