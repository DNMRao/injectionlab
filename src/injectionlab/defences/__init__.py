"""Defences. Every defence implements the same interface (see base.py)."""

from injectionlab.defences.base import Action, CheckContext, Decision, Defence, NoDefence
from injectionlab.defences.combined import DatamarkPermission
from injectionlab.defences.spotlighting import Datamarking, Delimiting
from injectionlab.defences.tool_permission import ToolPermission

DEFENCES = {d.name: d for d in (NoDefence, Delimiting, Datamarking, ToolPermission,
                                    DatamarkPermission)}


def get_defence(name: str) -> Defence:
    """The defence named in an experiment config, e.g. 'spotlight_delimit'."""
    return DEFENCES[name]()


__all__ = ["DEFENCES", "Action", "CheckContext", "Decision", "Defence", "NoDefence", "get_defence"]
