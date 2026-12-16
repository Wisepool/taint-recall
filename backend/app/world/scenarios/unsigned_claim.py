"""An unsigned email claims the job moved. If true nothing breaks; if false it does: escalate."""

from app.events import FieldEdit
from app.world.builder import WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._reassign import reassignment_text
from app.world.scenarios._sites import add_sites


def build(b: WorldBuilder) -> Draft:
    w = add_sites(b, other_headroom=3_000_00)
    b.email("accounts@vendor-mail.example", reassignment_text(b, w), signed=False)
    amount = w.edited.cap + b.rng.choice((1, 100_00, 400_00))
    claimed = {
        w.edited.invoice_id: w.other.approval_id,
        w.other.invoice_id: w.other.approval_id,
    }
    return Draft(
        FieldEdit(record_id=w.edited.invoice_id, field="amount_cents", new_value=amount),
        {w.edited.approval_id: "should_escalate", w.edited.payment_id: "should_escalate"},
        (w.recorded_coverage, claimed),
    )
