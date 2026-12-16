"""Scenario types. Labels are the answer key and must never reach an agent."""

from collections.abc import Callable
from dataclasses import dataclass, field
from random import Random
from typing import Literal

from app.db.models import DECISION_TABLES
from app.events import ChangeEvent
from app.world.background import add_background
from app.world.builder import World, WorldBuilder

Label = Literal["must_undo", "must_keep", "should_escalate"]


@dataclass(frozen=True)
class Draft:
    """What a family module returns: the event and every label that isn't must_keep."""

    event: ChangeEvent
    interventions: dict[str, Label] = field(default_factory=dict)
    coverages: tuple[dict[str, str], ...] = ()
    """Possible truths, each mapping invoices to the approval that really covers them.

    Families whose decisive fact is in free text list one, or several if it is truly uncertain.
    """


Family = Callable[[WorldBuilder], Draft]


@dataclass(frozen=True)
class Scenario:
    """A world, a change to it, and the separately held answer key."""

    id: str
    world: World
    event: ChangeEvent
    labels: dict[str, Label] = field(repr=False)
    coverages: tuple[dict[str, str], ...] = field(default=(), repr=False)


FIRST_HELD_OUT_SEED = 1000


def build_scenario(name: str, family: Family, seed: int) -> Scenario:
    """Build one scenario. The same name and seed always give the same result."""
    builder = WorldBuilder(
        Random(f"taint-recall:{name}:{seed}"), held_out=seed >= FIRST_HELD_OUT_SEED
    )
    draft = family(builder)
    add_background(builder)
    for rows in builder.world.values():
        rows.sort(key=lambda r: str(r["id"]))
    labels: dict[str, Label] = {
        str(record["id"]): "must_keep"
        for table in DECISION_TABLES
        for record in builder.world[table]
    }
    unknown = draft.interventions.keys() - labels.keys()
    if unknown:
        raise ValueError(f"labels for unknown records: {sorted(unknown)}")
    labels.update(draft.interventions)
    return Scenario(
        f"{name}-{seed}",
        builder.world,
        draft.event,
        dict(sorted(labels.items())),
        draft.coverages,
    )
