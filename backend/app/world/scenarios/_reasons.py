"""Wording in which an approver explains what an approval relied on."""

from app.world.builder import WorldBuilder, month_name
from app.world.scenarios._facts import FactWorld

_FACT_DEV = (
    "I agreed to the {month} {category} terms for {vendor} because they told us about {topic}.",
    "{vendor} wrote to us about {topic}, which is why I signed off their {month} {category}.",
)
_FACT_HELD_OUT = (
    "What settled {vendor}'s {month} {category} for me was hearing of {topic}.",
    "Without {topic} I would have turned down {vendor} for {month} {category}.",
    "Hearing about {topic} tipped the balance, so {vendor} got the {month} {category} deal.",
    "My yes to {vendor} for {month} {category} rests entirely on {topic}.",
)
_OTHER_DEV = (
    (
        "I agreed to the {month} {category} terms for {vendor} because of our signed contract. "
        "The message about {topic} played no part."
    ),
    (
        "{vendor}'s {month} {category} was signed off on the strength of last year's results, "
        "before anyone mentioned {topic}."
    ),
)
_OTHER_HELD_OUT = (
    (
        "I had heard of {topic} at {vendor}, but their {month} {category} got my yes purely on "
        "the inspection report."
    ),
    (
        "{vendor} won the {month} {category} on references alone. I only learned of {topic} "
        "afterwards."
    ),
    (
        "For the record, {topic} was irrelevant when I approved {month} {category} from {vendor}; "
        "the site visit convinced me."
    ),
)


def reason_text(b: WorldBuilder, w: FactWorld, category: str, *, relied_on_fact: bool) -> str:
    """Describe the reason without quoting any record id."""
    wording = (_FACT_DEV, _FACT_HELD_OUT) if relied_on_fact else (_OTHER_DEV, _OTHER_HELD_OUT)
    return b.phrase(*wording).format(
        month=month_name(w.period), category=category, vendor=w.vendor_name, topic=w.topic
    )
