"""Wording that moves the edited job under the other site's approval."""

from app.world.builder import WorldBuilder
from app.world.scenarios._sites import SiteWorld

_DEV = (
    (
        "We agreed to charge the {month} {category} by {vendor} at {site} to the {other} approval "
        "instead of its own."
    ),
    (
        "The {other} approval now also pays for what {vendor} did at {site} in {month} ({category}). "
        "Leave the {site} one unused."
    ),
)
_HELD_OUT = (
    (
        "{site} has no money left for {vendor}'s {month} {category}, so {other} is picking up that "
        "bill under its approval."
    ),
    (
        "Please book {vendor}'s {month} {category} for {site} against {other}. "
        "That is where it was signed off in the end."
    ),
    (
        "{other} owed {site} a favour, so {vendor}'s {month} {category} at {site} comes out of "
        "the {other} approval."
    ),
    (
        "Change of plan on {vendor}: the {site} {category} for {month} is funded from the {other} "
        "approval from now on."
    ),
)


def reassignment_text(b: WorldBuilder, w: SiteWorld) -> str:
    """Describe the move without quoting any record id."""
    return b.phrase(_DEV, _HELD_OUT).format(
        vendor=w.vendor_name, month=w.month, category=w.category,
        site=w.edited.site, other=w.other.site,
    )  # fmt: skip
