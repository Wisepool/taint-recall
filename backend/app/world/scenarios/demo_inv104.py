"""The fixed demo: INV-104 rises from $1,000 to $1,400.

APR-A mentions INV-104 only in a note and stays. APR-B never names it but caps March cleaning at
$1,200, so it is undone and its payment held. A signed work order corroborates the match.
"""

from app.events import FieldEdit
from app.world.builder import SITES, WorldBuilder
from app.world.scenario import Draft


def build(b: WorldBuilder) -> Draft:
    vendor = b.vendor("Quibblewick Cleaning", id="VEN-7")
    cleaning = b.work_order(vendor, "2026-03", "cleaning", site=SITES[0], id="WO-31")
    b.invoice(vendor, "2026-03", "cleaning", 1_000_00, work_order_id=cleaning, id="INV-104")
    supplies = b.work_order(vendor, "2026-03", "supplies", site=SITES[0], id="WO-32")
    b.invoice(vendor, "2026-03", "supplies", 250_00, work_order_id=supplies, id="INV-109")

    b.approval(vendor, "2026-03", "supplies", 300_00, linked_ids=("INV-109",), id="APR-A")
    b.edge("INV-109", "APR-A", "input_to")
    b.note(vendor, "See INV-104 for March pricing.", subject_id="APR-A")
    b.payment("APR-A", "March supplies", invoice_id="INV-109", id="PAY-A")

    b.approval(vendor, "2026-03", "cleaning", 1_200_00, id="APR-B")
    b.payment("APR-B", "March cleaning, balance due", id="PAY-B")
    return Draft(
        FieldEdit(record_id="INV-104", field="amount_cents", new_value=1_400_00),
        {"APR-B": "must_undo", "PAY-B": "must_undo"},
    )
