"""Registry of scenario families."""

from app.world.scenario import Family
from app.world.scenarios import (
    amount_decrease,
    cosmetic_edit,
    explicit_beyond_cap,
    explicit_within_cap,
    implicit_cap,
    mention_only,
    settled_breach,
)

FAMILIES: dict[str, Family] = {
    "explicit_within_cap": explicit_within_cap.build,
    "explicit_beyond_cap": explicit_beyond_cap.build,
    "mention_only": mention_only.build,
    "implicit_cap": implicit_cap.build,
    "cosmetic_edit": cosmetic_edit.build,
    "amount_decrease": amount_decrease.build,
    "settled_breach": settled_breach.build,
}
