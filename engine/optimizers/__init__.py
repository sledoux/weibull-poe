"""Specialists. Each module in this folder looks at one part of a build and has

    NAME = "gear"                                   # shown to the player
    def propose(finder, options): -> list[Proposal]   # best first, each on its own on top of finder.base

It must not leave the build changed. New kinds of change are registered with engine.changes.register at import
time, so worker processes know them too: load_all() runs in every worker.
"""
from importlib import import_module
from pkgutil import iter_modules


def load_all():
    return [import_module(f"{__name__}.{m.name}") for m in iter_modules(__path__) if not m.name.startswith("_")]
