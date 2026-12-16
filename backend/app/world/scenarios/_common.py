"""Building blocks shared by scenario families."""

from dataclasses import dataclass

from app.world.builder import CATEGORIES, WorldBuilder, month_name


@dataclass(frozen=True)
class Job:
    """One vendor's invoiced job and the approval that covers it."""

    vendor_id: str
    period: str
    category: str
    amount: int
    cap: int
    invoice_id: str
    approval_id: str


def add_job(
    b: WorldBuilder, *, linked: bool, vendor_id: str | None = None, period: str | None = None,
    category: str | None = None,
) -> Job:  # fmt: skip
    """Add an invoice, its signed work order and a capped approval with headroom.

    When not linked, the approval and invoice share only vendor, period and category.
    """
    vendor_id = vendor_id or b.vendor()
    period = period or f"2026-{b.rng.randint(2, 5):02d}"
    category = category or b.rng.choice(CATEGORIES)
    amount = b.rng.randrange(500_00, 2_000_00, 50_00)
    cap = amount + b.rng.randrange(100_00, 400_00, 50_00)
    work_order = b.work_order(vendor_id, period, category)
    invoice = b.invoice(vendor_id, period, category, amount, work_order_id=work_order)
    approval = b.approval(vendor_id, period, category, cap, linked_ids=(invoice,) if linked else ())
    if linked:
        b.edge(invoice, approval, "input_to")
    return Job(vendor_id, period, category, amount, cap, invoice, approval)


def add_payment(b: WorldBuilder, job: Job, *, names_invoice: bool, settled: bool = False) -> str:
    """Add the payment made under a job's approval."""
    return b.payment(
        job.approval_id, f"{month_name(job.period)} {job.category}",
        invoice_id=job.invoice_id if names_invoice else None,
        amount_cents=job.amount if settled else None,
        status="settled" if settled else "scheduled",
    )  # fmt: skip


def add_other_month(b: WorldBuilder, job: Job) -> Job:
    """Add the same vendor's job in a later month, which the change must not touch."""
    period = f"2026-{int(job.period[5:]) + 1:02d}"
    other = add_job(
        b, linked=b.rng.random() < 0.5, vendor_id=job.vendor_id, period=period,
        category=job.category,
    )  # fmt: skip
    add_payment(b, other, names_invoice=False)
    return other


def over_cap(b: WorldBuilder, job: Job) -> int:
    """Pick an amount above the job's cap, sometimes by a single cent."""
    return job.cap + b.rng.choice((1, 50_00, 200_00, 750_00))


def within_cap(b: WorldBuilder, job: Job) -> int:
    """Pick an increase that stays within the cap, sometimes exactly at it."""
    return b.rng.choice((job.cap, b.rng.randrange(job.amount + 1, job.cap)))
