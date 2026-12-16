"""The fact also has a signed contract behind it, so it stands without the email."""

from app.events import SourcePoisoned
from app.world.builder import CATEGORIES, WorldBuilder
from app.world.scenario import Draft
from app.world.scenarios._facts import add_fact, add_terms


def build(b: WorldBuilder) -> Draft:
    w = add_fact(b, also_signed=True)
    add_terms(b, w, b.rng.choice(CATEGORIES), linked_ids=(w.fact_id,))
    return Draft(SourcePoisoned(record_id=w.email_id))
