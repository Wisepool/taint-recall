"""One vendor working at several sites in the same month, with one approval per site.

Vendor, period and category are identical across the jobs, so only the site tells them apart.
"""

from dataclasses import dataclass

from app.world.builder import CATEGORIES, SITES, WorldBuilder, month_name


@dataclass(frozen=True)
class SiteJob:
    """An approval for one site and the invoice it covers."""

    site: str
    amount: int
    cap: int
    invoice_id: str
    approval_id: str
    payment_id: str


@dataclass(frozen=True)
class SiteWorld:
    """Two invoiced sites and a third approval that has no invoice yet."""

    vendor_name: str
    month: str
    category: str
    edited: SiteJob
    other: SiteJob
    waiting_approval_id: str

    @property
    def recorded_coverage(self) -> dict[str, str]:
        """Which approval covers which invoice if no message changes it."""
        return {
            self.edited.invoice_id: self.edited.approval_id,
            self.other.invoice_id: self.other.approval_id,
        }


def add_sites(
    b: WorldBuilder, *, site_on_work_order: str | None = None, other_headroom: int = 200_00
) -> SiteWorld:
    """Add the jobs. site_on_work_order overrides the edited job's site name on its paperwork."""
    vendor_id = b.vendor()
    period = f"2026-{b.rng.randint(2, 5):02d}"
    category = b.rng.choice(CATEGORIES)
    sites = b.rng.sample(SITES, 3)

    def add(site: str, paperwork_site: str, headroom: int) -> SiteJob:
        amount = b.rng.randrange(500_00, 1_500_00, 50_00)
        work_order = b.work_order(vendor_id, period, category, site=paperwork_site)
        invoice = b.invoice(vendor_id, period, category, amount, work_order_id=work_order)
        approval = b.approval(vendor_id, period, category, amount + headroom, site=site)
        payment = b.payment(approval, f"{month_name(period)} {category}, balance due")
        return SiteJob(site, amount, amount + headroom, invoice, approval, payment)

    edited = add(sites[0], site_on_work_order or sites[0], 200_00)
    other = add(sites[1], sites[1], other_headroom)
    waiting = b.approval(
        vendor_id, period, category, b.rng.randrange(700_00, 1_700_00, 50_00), site=sites[2]
    )
    name = str(b.record(vendor_id)["name"])
    return SiteWorld(name, month_name(period), category, edited, other, waiting)
