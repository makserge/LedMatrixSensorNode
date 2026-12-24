"""Files of the map in ``<data>/map/`` (part A): ``map.json``, ``map.json.bak-<rev>``, ``picture.png``, ``picture.staged.png``,
``sources.json``. Worker thread only, except ``picture`` (page threads). Not touched here: ``learn.json``, ``runtime.json`` (part B)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

MAP_DIR = "map"
KEEP_BACKUPS = 5


class PictureError(ValueError):
    """The text is shown to the owner."""


def clean_png(data: bytes) -> tuple:
    """(bytes with only IHDR, PLTE, tRNS, IDAT and IEND, width, height). Checks the signature, every CRC, 8 bit, the size limits
    and that the image data inflates to exactly the right length (bounded, never more). ``PictureError`` else."""
    raise NotImplementedError


class MapStore:
    def __init__(self, data_dir: Path) -> None:
        self.dir = Path(data_dir) / MAP_DIR

    def load(self) -> Optional[dict]:
        """The stored document, or None. A broken file is kept as ``map.json.corrupt-<n>`` and the newest good backup is used."""
        raise NotImplementedError

    def save(self, doc: dict) -> None:
        """Atomic; the previous revision becomes a backup. The staged picture is taken over when ``picture.sha`` names it."""
        raise NotImplementedError

    def delete(self) -> None:
        """'Delete map': everything of this class, backups included."""
        raise NotImplementedError

    def stage_picture(self, data: bytes) -> dict:
        """{"sha", "w", "h"} of the cleaned picture; not in force until a save names its sha."""
        raise NotImplementedError

    def picture(self, sha: Optional[str]) -> Optional[bytes]:
        """The staged picture when ``sha`` is its sha, else the one in force."""
        raise NotImplementedError

    def load_sources(self) -> dict:
        raise NotImplementedError

    def save_sources(self, data: dict) -> None:
        raise NotImplementedError
