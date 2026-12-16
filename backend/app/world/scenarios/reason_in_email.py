"""Two approvals recorded no reason. Signed emails show only one relied on the bad fact."""

from app.events import SourcePoisoned
from app.world.builder import CATEGORIES, WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._facts import add_fact, add_terms
from app.world.scenarios._reasons import reason_text


def build(b: WorldBuilder) -> Draft:
    w = add_fact(b)
    relied, independent = b.rng.sample(CATEGORIES, 2)
    approval, payment = add_terms(b, w, relied)
    add_terms(b, w, independent)
    for category, on_fact in ((relied, True), (independent, False)):
        body = reason_text(b, w, category, relied_on_fact=on_fact)
        b.email("approver@facilities.example", body, signed=True)
    return Draft(
        SourcePoisoned(record_id=w.email_id),
        dict.fromkeys((w.fact_id, approval, payment), "must_undo"),
    )
