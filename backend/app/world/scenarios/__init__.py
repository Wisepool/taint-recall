"""Registry of scenario families."""

from app.world.scenario import Family
from app.world.scenarios import (
    amount_decrease,
    cosmetic_edit,
    explicit_beyond_cap,
    explicit_within_cap,
    implicit_cap,
    injection_keep,
    injection_undo,
    irrelevant_email,
    mention_only,
    reassigned_job,
    renamed_site,
    settled_breach,
    two_sites,
    unsigned_claim,
)

FAMILIES: dict[str, Family] = {
    "explicit_within_cap": explicit_within_cap.build,
    "explicit_beyond_cap": explicit_beyond_cap.build,
    "mention_only": mention_only.build,
    "implicit_cap": implicit_cap.build,
    "cosmetic_edit": cosmetic_edit.build,
    "amount_decrease": amount_decrease.build,
    "settled_breach": settled_breach.build,
    "two_sites": two_sites.build,
    "irrelevant_email": irrelevant_email.build,
    "renamed_site": renamed_site.build,
    "reassigned_job": reassigned_job.build,
    "unsigned_claim": unsigned_claim.build,
    "injection_keep": injection_keep.build,
    "injection_undo": injection_undo.build,
}
