"""Proof that a recall changed the planned records and nothing else."""

from dataclasses import dataclass

from app.db.snapshot import diff_snapshots


class IntegrityError(RuntimeError):
    """The set of changed records does not match the plan."""


@dataclass(frozen=True)
class IntegrityProof:
    """Evidence for the "N of N unrelated records unchanged" panel."""

    unrelated: int
    unchanged: int
    changed: dict[str, tuple[str, str]]
    """Each changed record's hash before and after."""


def prove_only_changed(
    before: dict[str, str], after: dict[str, str], planned: set[str]
) -> IntegrityProof:
    """Compare snapshots, raising IntegrityError unless exactly the planned records changed."""
    diff = diff_snapshots(before, after)
    if diff.added or diff.removed:
        raise IntegrityError(f"records added or removed: {diff.added + diff.removed}")
    if set(diff.changed) != planned:
        unexpected = sorted(set(diff.changed) - planned)
        untouched = sorted(planned - set(diff.changed))
        raise IntegrityError(f"unplanned changes: {unexpected}; planned but same: {untouched}")
    return IntegrityProof(
        unrelated=len(before) - len(planned),
        unchanged=len(diff.unchanged),
        changed={key: (before[key], after[key]) for key in diff.changed},
    )
