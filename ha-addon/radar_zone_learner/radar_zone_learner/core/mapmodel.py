"""The map document: structure, limits, ids (part A). Pure. The lists of actions inside a zone are part B's (``actionmodel``)."""
from __future__ import annotations

from typing import Optional


def empty_doc() -> dict:
    """What the page starts from when there is no map yet (``rev`` 0)."""
    raise NotImplementedError


def validate(doc: object, old: Optional[dict], node_prefix: str) -> tuple:
    """(clean document or None, [Issue]). Never raises for any JSON value.

    - ``None`` when there is an error; unknown keys are dropped; numbers are rounded to what the contract says;
    - names: control characters removed, stripped, cut to ``MAX_NAME``, not empty;
    - ``new<n>`` ids get the next free id (``next_zone`` / ``next_source`` of the document in force: an id is never used again);
    - the attached source gets ``node_prefix`` from the options; no other source may have that prefix, and no two the same;
    - ``enter``, ``leave.conditions``, ``leave.steps``, ``leave.after_s`` and ``on_sensor_loss`` are copied **as they came** when
      they are JSON of the right outer type; their inside is judged by ``actionmodel.validate_zone``."""
    raise NotImplementedError


def shape_only(doc: dict) -> dict:
    """The document without any list of actions, to see whether a save changes more than shapes."""
    raise NotImplementedError
