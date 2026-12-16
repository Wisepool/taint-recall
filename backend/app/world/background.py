"""Unrelated records that surround every scenario. None may be touched by a recall."""

from app.world.builder import CATEGORIES, WorldBuilder, month_name


def add_background(b: WorldBuilder, vendors: int = 14) -> None:
    """Add self-consistent vendors whose records never involve the scenario's vendors."""
    for category in CATEGORIES:
        b.add(
            "budgets", "BUD", None, category=category, period="2026-03",
            limit_cents=b.rng.randrange(20_000_00, 40_000_00, 500_00), currency="USD",
        )  # fmt: skip
    for _ in range(vendors):
        vendor_id = b.vendor()
        for month in sorted(b.rng.sample(range(1, 7), 3)):
            period = f"2026-{month:02d}"
            category = b.rng.choice(CATEGORIES)
            amount = b.rng.randrange(200_00, 3_000_00, 50_00)
            work_order = b.work_order(vendor_id, period, category)
            paid = b.rng.random() < 0.4
            invoice = b.invoice(
                vendor_id, period, category, amount,
                work_order_id=work_order, status="paid" if paid else "open",
            )  # fmt: skip
            linked = b.rng.random() < 0.6
            approval = b.approval(
                vendor_id, period, category, amount + b.rng.randrange(0, 500_00, 50_00),
                linked_ids=(invoice,) if linked else (),
            )  # fmt: skip
            b.payment(
                approval, f"{month_name(period)} {category}",
                invoice_id=invoice if linked else None,
                amount_cents=amount if paid else None,
                status="settled" if paid else "scheduled",
            )  # fmt: skip
            if linked:
                b.edge(invoice, approval, "input_to")
        name = b.record(vendor_id)["name"]
        topic = b.rng.choice(("the holiday rota", "a new phone number", "gate codes"))
        b.email("desk@facilities.example", f"{name} wrote to us about {topic}.", signed=True)
        b.note(vendor_id, b.rng.choice(("Prefers morning visits.", "Parking is behind the hall.")))
