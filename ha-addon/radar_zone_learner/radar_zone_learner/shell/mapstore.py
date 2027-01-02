"""Files of the map in ``<data>/map/`` (part A): ``map.json``, ``map.json.bak-<rev>``, ``picture.png``, ``picture.staged.png``,
``sources.json``, ``places.json``, ``heat.json`` (is the switch on) and ``heat/<day>.json``. Worker thread; the picture methods are for page threads too (a lock keeps a save and an upload apart). Not touched here:
``learn.json``, ``runtime.json`` (part B)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import struct
import threading
import zlib
from pathlib import Path
from typing import Callable, Optional

from ..core import heatlog
from ..core.maptypes import MAX_PICTURE_BYTES, MAX_PICTURE_SIDE
from .persistence import atomic_write

MAP_DIR = "map"
KEEP_BACKUPS = 5
KEEP_CORRUPT = 3
MAP_NAME, PICTURE, STAGED, SOURCES, PLACES, HEAT, HEAT_DIR = "map.json", "picture.png", "picture.staged.png", "sources.json", "places.json", "heat.json", "heat"
BACKUP_RE = re.compile(r"^map\.json\.bak-([0-9]+)\Z")
CORRUPT_RE = re.compile(r"^map\.json\.corrupt-([0-9]+)\Z")
SIGNATURE = b"\x89PNG\r\n\x1a\n"
KEEP_CHUNKS = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
INFLATE_STEP = 1 << 18

log = logging.getLogger("radar_zone_learner.map")


class PictureError(ValueError):
    """The text is shown to the owner."""


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _check_pixels(parts: list, w: int, h: int, channels: int) -> None:
    """The image data inflate to ``h`` rows of a filter byte (0..4) and ``w`` pixels. In small steps: 4000 x 4000 pixels are 64 MB."""
    row = 1 + w * channels
    want, got = row * h, 0
    z = zlib.decompressobj()
    try:
        for part in parts:
            while part:
                out = z.decompress(part, INFLATE_STEP)
                part = z.unconsumed_tail
                if any(b > 4 for b in out[(-got) % row::row]):
                    raise PictureError("The picture is damaged.")
                got += len(out)
                if got > want:
                    raise PictureError("The picture is damaged.")
                if z.eof:
                    break
                if not out and part:
                    raise PictureError("The picture is damaged.")
        while not z.eof:                                             # what is still inside the decompressor
            out = z.decompress(z.unconsumed_tail, INFLATE_STEP)
            if any(b > 4 for b in out[(-got) % row::row]):
                raise PictureError("The picture is damaged.")
            got += len(out)
            if not out or got > want:
                break
    except zlib.error:
        raise PictureError("The picture is damaged.") from None
    if not z.eof or got != want:
        raise PictureError("The picture is damaged.")


def clean_png(data: bytes) -> tuple:
    """(bytes with only IHDR, PLTE, tRNS, IDAT and IEND, width, height). Checks the signature, every CRC, 8 bit, the size limits
    and that the image data inflates to exactly the right length (bounded, never more). ``PictureError`` else."""
    if len(data) > MAX_PICTURE_BYTES:
        raise PictureError("The picture is too large.")
    if data[:8] != SIGNATURE:
        raise PictureError("This is not a PNG picture.")
    pos, chunks, ended = 8, [], False
    while pos + 12 <= len(data) and not ended:
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if len(body) != n or data[pos + 8 + n:pos + 12 + n] != struct.pack(">I", zlib.crc32(kind + body)):
            raise PictureError("The picture is damaged.")
        if kind in KEEP_CHUNKS:
            chunks.append((kind, body))
        elif not kind[0] & 0x20:                                      # a chunk a reader must understand
            raise PictureError("The picture has an unusual form. Save it as an ordinary PNG.")
        ended = kind == b"IEND"
        pos += 12 + n
    kinds = [k for k, _ in chunks]
    if not ended or not kinds or kinds[0] != b"IHDR" or kinds.count(b"IHDR") != 1 or len(chunks[0][1]) != 13 or b"IDAT" not in kinds:
        raise PictureError("The picture is damaged.")
    w, h, depth, color, comp, filt, lace = struct.unpack(">IIBBBBB", chunks[0][1])
    if not (1 <= w <= MAX_PICTURE_SIDE and 1 <= h <= MAX_PICTURE_SIDE):
        raise PictureError("The picture is %d x %d; at most %d x %d are possible." % (w, h, MAX_PICTURE_SIDE, MAX_PICTURE_SIDE))
    if depth != 8 or color not in CHANNELS or comp or filt or lace:
        raise PictureError("The picture has an unusual form. Save it as an ordinary PNG.")
    first = kinds.index(b"IDAT")
    if set(kinds[first:-1]) != {b"IDAT"}:                             # one block of image data, everything else before it
        raise PictureError("The picture is damaged.")
    head = {b"PLTE": [b for k, b in chunks if k == b"PLTE"], b"tRNS": [b for k, b in chunks if k == b"tRNS"]}
    plte, trns = head[b"PLTE"], head[b"tRNS"]
    if len(plte) > 1 or len(trns) > 1 or (color == 3 and not plte) or (color in (0, 4) and plte) or (color in (4, 6) and trns) \
            or any(not b or len(b) % 3 or len(b) > 768 for b in plte):
        raise PictureError("The picture is damaged.")
    if trns and not ({0: len(trns[0]) == 2, 2: len(trns[0]) == 6}.get(color, bool(plte) and 1 <= len(trns[0]) <= len(plte[0]) // 3)):
        raise PictureError("The picture is damaged.")
    pixels = [b for k, b in chunks if k == b"IDAT"]
    _check_pixels(pixels, w, h, CHANNELS[color])
    out = SIGNATURE + _chunk(b"IHDR", chunks[0][1]) + b"".join(_chunk(b"PLTE", b) for b in plte) + b"".join(_chunk(b"tRNS", b) for b in trns)
    return out + _chunk(b"IDAT", b"".join(pixels)) + _chunk(b"IEND", b""), w, h


def _size(png: bytes) -> tuple:
    return struct.unpack(">II", png[16:24])


def sha_of(png: bytes) -> str:
    return hashlib.sha256(png).hexdigest()[:12]


class MapStore:
    def __init__(self, data_dir: Path) -> None:
        self.dir = Path(data_dir) / MAP_DIR
        self._lock = threading.Lock()
        self._known: dict = {}                       # file name -> (sha, w, h) of the pictures, None = there is none

    # ------------------------------------------------------------ the document
    def load(self, check: Optional[Callable[[dict], Optional[dict]]] = None) -> Optional[dict]:
        """The stored document, or None. A broken file is kept as ``map.json.corrupt-<n>`` and the newest good backup is used.
        ``check``: gives the document to use, or None (or raises ValueError) when it is not a valid one."""
        path = self.dir / MAP_NAME
        doc = self._read(path, check) if path.exists() else None
        damaged = doc is None and path.exists()
        if damaged:
            self._quarantine(path)
        # no map.json beside a damaged one: an earlier start used a backup and did not write it back
        if doc is None and (damaged or (not path.exists() and self._numbered(CORRUPT_RE))):
            for rev, bak in self._numbered(BACKUP_RE):
                doc = self._read(bak, check)
                if doc is not None:
                    log.warning("the map could not be read: revision %d is used", rev)
                    self._restore(bak, path)
                    break
            else:
                log.error("the map could not be read and there is no backup: the app starts without a map")
        if doc is not None:
            self._take_staged(doc)                   # a stop between the two writes of ``save``
        return doc

    @staticmethod
    def _restore(backup: Path, path: Path) -> None:
        """The backup in use is ``map.json`` again, for the next start; not over a damaged one that could not be renamed."""
        if path.exists():
            return
        try:
            atomic_write(path, backup.read_bytes())
        except OSError as exc:
            log.error("the backup of the map cannot be written back: %s", exc.__class__.__name__)

    @staticmethod
    def _read(path: Path, check) -> Optional[dict]:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or not all(type(doc.get(k)) is int and doc[k] >= 0 for k in ("rev", "next_zone", "next_source")):
                return None
            return check(doc) if check is not None else doc
        except (OSError, ValueError, RecursionError):
            return None

    def _numbered(self, regex) -> list:
        """[(number, path)], the highest number first."""
        try:
            found = [(int(m.group(1)), p) for p in self.dir.iterdir() for m in (regex.match(p.name),) if m]
        except OSError:
            return []
        return sorted(found, reverse=True)

    def _quarantine(self, path: Path) -> None:
        old = self._numbered(CORRUPT_RE)
        try:
            path.replace(self.dir / ("map.json.corrupt-%d" % (old[0][0] + 1 if old else 1)))
        except OSError as exc:
            log.error("the damaged map cannot be renamed: %s", exc.__class__.__name__)
        self._drop([p for _, p in old[KEEP_CORRUPT - 1:]])

    @staticmethod
    def _drop(paths) -> None:
        for p in paths:
            try:
                p.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("cannot delete %s: %s", p.name, exc.__class__.__name__)

    def save(self, doc: dict) -> None:
        """Atomic; the previous revision becomes a backup. The staged picture is taken over when ``picture.sha`` names it. OSError when
        it could not be written: the old map stays."""
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / MAP_NAME
        try:
            old = path.read_bytes()
            rev = int(json.loads(old)["rev"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        else:
            atomic_write(self.dir / ("map.json.bak-%d" % rev), old)
        atomic_write(path, json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"))
        self._drop([p for _, p in self._numbered(BACKUP_RE)[KEEP_BACKUPS:]])
        self._take_staged(doc)

    def delete(self) -> None:
        """'Delete map': everything of this class, backups included."""
        with self._lock:
            paths = [self.dir / n for n in (MAP_NAME, PICTURE, STAGED, SOURCES, PLACES)]
            paths += [p.with_name(p.name + ".tmp") for p in paths]
            self._drop(paths + [p for r in (BACKUP_RE, CORRUPT_RE) for _, p in self._numbered(r)])
            self._known = {}
        self._drop([self.dir / HEAT])
        self.delete_heat()

    # ------------------------------------------------------------ heat maps
    def heat_on(self) -> bool:
        return self._load(HEAT, "heat maps are not collected").get("on") is True

    def set_heat_on(self, on: bool) -> None:
        self._save(HEAT, {"schema": 1, "on": on})

    def heat_days(self) -> list:
        """The days there is a file of, the newest first."""
        try:
            return sorted((p.stem for p in (self.dir / HEAT_DIR).iterdir() if p.suffix == ".json" and heatlog.DAY_RE.match(p.stem)), reverse=True)
        except OSError:
            return []

    def load_heat(self, day: str) -> Optional[dict]:
        """Any thread. None: there is none, or it cannot be read."""
        try:
            return heatlog.clean(json.loads((self.dir / HEAT_DIR / (day + ".json")).read_text(encoding="utf-8")))
        except (OSError, ValueError, RecursionError):
            return None

    def save_heat(self, data: dict) -> None:
        """OSError when it cannot be written. Days that are too old go."""
        folder = self.dir / HEAT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / (data["day"] + ".json"), json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        self._drop([folder / (d + ".json") for d in self.heat_days()[heatlog.KEEP_DAYS:]])

    def delete_heat(self) -> None:
        self._drop([self.dir / HEAT_DIR / (d + ".json") for d in self.heat_days()])

    # ------------------------------------------------------------ the picture
    def _info(self, name: str) -> Optional[tuple]:
        """(sha, w, h) of a picture file; under the lock."""
        if name not in self._known:
            try:
                data = (self.dir / name).read_bytes()
                self._known[name] = (sha_of(data), *_size(data))
            except (OSError, struct.error):
                self._known[name] = None
        return self._known[name]

    def _take_staged(self, doc: dict) -> None:
        sha = (doc.get("picture") or {}).get("sha")
        with self._lock:
            now, staged = self._info(PICTURE), self._info(STAGED)
            if staged is None or (now is not None and now[0] == sha):
                return
            if staged[0] == sha:
                try:
                    (self.dir / STAGED).replace(self.dir / PICTURE)
                except OSError as exc:
                    log.error("the new picture could not be stored: %s", exc.__class__.__name__)
                    return
                self._known = {PICTURE: staged, STAGED: None}

    def stage_picture(self, data: bytes) -> dict:
        """{"sha", "w", "h"} of the cleaned picture; not in force until a save names its sha."""
        png, w, h = clean_png(data)
        sha = sha_of(png)
        with self._lock:
            now = self._info(PICTURE)
            if now is None or now[0] != sha:
                self.dir.mkdir(parents=True, exist_ok=True)
                atomic_write(self.dir / STAGED, png)
                self._known[STAGED] = (sha, w, h)
        return {"sha": sha, "w": w, "h": h}

    def picture_size(self, sha: str) -> Optional[tuple]:
        """(w, h) of the picture with this sha, staged or in force; None when there is no such picture."""
        with self._lock:
            for name in (PICTURE, STAGED):
                info = self._info(name)
                if info is not None and info[0] == sha:
                    return info[1], info[2]
        return None

    def picture(self, sha: Optional[str]) -> Optional[bytes]:
        """The staged picture when ``sha`` is its sha, else the one in force."""
        with self._lock:
            staged = self._info(STAGED)
            name = STAGED if staged is not None and staged[0] == sha else PICTURE
            try:
                return (self.dir / name).read_bytes()
            except OSError:
                return None

    # ------------------------------------------------------------ what was learned about the sensors
    def load_sources(self) -> dict:
        return self._load(SOURCES, "directions are estimated again")

    def save_sources(self, data: dict) -> None:
        self._save(SOURCES, data)

    # ------------------------------------------------------------ suggested places somebody said no to
    def load_places(self) -> dict:
        return self._load(PLACES, "places that were refused are suggested again")

    def save_places(self, data: dict) -> None:
        self._save(PLACES, data)

    def _load(self, name: str, so: str) -> dict:
        try:
            data = json.loads((self.dir / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError):
            log.warning("%s cannot be read: %s", name, so)
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, name: str, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write(self.dir / name, json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"))
