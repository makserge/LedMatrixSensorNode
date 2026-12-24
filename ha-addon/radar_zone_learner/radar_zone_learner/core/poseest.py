"""Direction and mirroring from where people walked (part A). Pure; design section 3."""
from __future__ import annotations

from typing import Optional, Sequence

from .maptypes import PoseEstimate

STEP_DEG = 2
MIN_WALK_S = 30 * 60
MIN_CELLS = 40
MIN_SHARE = 0.75
MIN_LEAD = 0.05
OTHER_DEG = 20
APPLY_DEG = 3
JUMP_DEG = 20                        # a later change larger than this needs two nights in a row


def first_heading(x_cm: float, y_cm: float, floor) -> int:
    """Before any data: from the tapped point towards the largest open floor."""
    raise NotImplementedError


def estimate(walk: Sequence, floor, x_cm: float, y_cm: float, now_ms: int) -> PoseEstimate:
    """``walk``: [[x_cm, y_cm, seconds], ...] in radar centimetres (``Source.heat("walk")``)."""
    raise NotImplementedError


class PoseTracker:
    """Per source: the estimate, the pose in force, the two-nights rule, undone estimates. Persisted in ``sources.json``."""

    def in_force(self, sid: str, pose: dict) -> dict:
        """The drawn pose with ``heading_deg`` / ``mirror`` replaced where their mode is "auto" and an estimate is applied."""
        raise NotImplementedError

    def update(self, sid: str, est: PoseEstimate, pose: dict, now_ms: int, nightly: bool) -> Optional[object]:
        """The ``Adjustment`` (id "pose:...") when the pose in force changed."""
        raise NotImplementedError

    def undo(self, adjustment_id: str) -> bool:
        raise NotImplementedError
