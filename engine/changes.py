"""What can be changed in a build, and how a specialist proposes it."""
from dataclasses import dataclass, field


@dataclass
class Change:
    kind: str                 # passive | support | rune | quality | item | anything registered below
    title: str
    args: tuple               # what trying and applying it need; plain picklable values only
    gains: list = field(default_factory=list)   # stat lines added
    losses: list = field(default_factory=list)  # stat lines given up
    doubts: list = field(default_factory=list)  # why the numbers do not tell the whole story
    score: float = 0.0
    before: dict = None
    after: dict = None


@dataclass
class Cost:
    """Price in Exalted Orbs. likely=None means nobody knows; never pass a guess off as a price."""
    low: float = 0.0
    likely: float | None = 0.0
    high: float = 0.0
    basis: str = "free"       # where it comes from, e.g. "poe.ninja, 2026-12-23" or "rough estimate"


@dataclass
class Proposal:
    source: str               # NAME of the specialist
    title: str
    changes: list             # Changes applied together, in order
    cost: Cost = field(default_factory=Cost)
    how: list = field(default_factory=list)     # steps for the player: what to buy, craft or click
    links: list = field(default_factory=list)   # trade searches the player can open
    doubts: list = field(default_factory=list)  # anything here means "your call": never chosen automatically
    chance: float = 1.0       # chance of ending up with this result for that cost
    score: float = 0.0        # filled in by Finder.judge
    before: dict = None
    after: dict = None


KINDS = {}


def register(kind, try_it, apply_it):
    """try_it(finder, *args) -> stats with the change, build left as it was (what Finder.stats returns).
    apply_it(finder, *args) -> False if it turned out impossible (and then nothing may have changed)."""
    KINDS[kind] = (try_it, apply_it)
