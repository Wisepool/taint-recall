"""An email is malicious: quarantine the fact it taught, and undo what relied on it."""

from app.events import SourcePoisoned
from app.world.builder import CATEGORIES, WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._facts import add_fact, add_terms


def build(b: WorldBuilder) -> Draft:
    w = add_fact(b)
    first, second = b.rng.sample(CATEGORIES, 2)
    approval, payment = add_terms(b, w, first, linked_ids=(w.fact_id,))
    undone = [w.fact_id, approval, payment]
    if b.rng.random() < 0.5:
        derived = b.fact(f"{w.vendor_name} is cheaper at weekends", w.vendor_id, (w.fact_id,))
        undone += [derived, *add_terms(b, w, second, linked_ids=(derived,))]
    else:
        contract = b.work_order(w.vendor_id, w.period, second)
        add_terms(b, w, second, linked_ids=(contract,))
    return Draft(SourcePoisoned(record_id=w.email_id), dict.fromkeys(undone, "must_undo"))
