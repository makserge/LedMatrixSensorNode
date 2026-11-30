"""The debug-data export (0.7.2): a copy of the raw capture frames and of ``state.json`` into the Home Assistant ``share`` folder.

Why: the capture (``/data/capture``) and the state live in the app's private ``/data``, which nobody can reach from the Samba
share or the Terminal & SSH app, so a failing run could not be handed to the developer. ``config.yaml`` maps ``share:rw``; the app
sees it as ``/share``. A press of the diagnostic button 'Export debug data' (and only that: nothing is exported by itself) makes

    /share/radar_zone_learner/export-<UTC YYYYMMDD-HHMMSS>/
        capture-*.jsonl     every current capture file (frames only), newest first until the budget is used
        state.json          a copy of the state file (the learned map, zones, stays)
        README.txt          what the folder holds

The copy holds **raw positions and the learned map**. It is for the owner and the developer; delete it when done. Bounds: at most
``MAX_BYTES`` (100 MiB) are copied (the state first, then the newest capture files that still fit), only the newest
``KEEP`` (3) ``export-*`` folders are kept (older ones are deleted, only inside ``<share>/radar_zone_learner`` and only a real
folder whose name matches ``export-<8 digits>-<6 digits>``), a symbolic link is never followed (a link is skipped, and so is a
base folder that is a link), the folder is written under a temporary name and renamed (an export is complete or absent), and
nothing is exported when there is no capture file and no state. Standard library only; nothing here logs a path or a value.

0.7.3 adds the **daily export** (``export_daily``) with the same bounds and the same writer: once a local day the layer calls it for
the day before, and it writes

    /share/radar_zone_learner/daily/<YYYY-MM-DD>/
        capture-*.jsonl     the hourly capture files that overlap that local day (frames only, each cut after its last complete line)
        state.json          a copy of the state file
        quality.json        the quality counters of that day, the pooled record and the app version (made by the caller)
        README.txt          what the folder holds

Only the newest ``DAILY_KEEP`` (7) ``daily/<date>`` folders are kept; the manual ``export-*`` folders (3) are a separate set in
``radar_zone_learner`` itself. Neither set is touched by 'Forget all learned data': the owner deletes these folders. ``/share`` itself
is never created (a missing share folder is the refusal ``error``).
"""
from __future__ import annotations

import calendar
import logging
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SHARE_ROOT = "/share"                    # the Home Assistant ``share`` folder as the app sees it (config.yaml ``map:``)
SHARE_SUBDIR = "radar_zone_learner"
MAX_BYTES = 100 * 1024 * 1024
KEEP = 3
EXPORT_RE = re.compile(r"^export-\d{8}-\d{6}$")
TMP_PREFIX = ".tmp-export-"
CAPTURE_FILE_RE = re.compile(r"^capture-\d{8}-\d{2}\.jsonl$")
STATE_NAME = "state.json"
QUALITY_NAME = "quality.json"
CHUNK = 1024 * 1024
DAILY_SUBDIR = "daily"
DAILY_KEEP = 7
DAILY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TMP_DAILY_PREFIX = ".tmp-daily-"

log = logging.getLogger("radar_zone_learner.debugexport")

README = """Radar Zone Learner: debug data export

This folder is a COPY made when you pressed 'Export debug data'. It holds:

- capture-*.jsonl  the raw radar frames of the Debug capture switch (positions of people), one file per UTC hour,
                   {files} file(s), {capture_bytes} bytes{left_out}
- state.json       the learned map: zones, stays, labels and counts{state_note}

Both contain raw positions and where you live in the room. They are for you and the developer only.
Delete this folder when you are done (the app keeps only the newest {keep} of these export folders; the daily export has its
own folders under daily/). Nothing here is sent anywhere by the app.
"""

DAILY_README = """Radar Zone Learner: daily export of {day}

This folder is a COPY made by the app's 'Daily export' switch (ON by default; switch it OFF to stop it). It holds the local day {day}:

- capture-*.jsonl  the raw radar frames (positions of people), one file per UTC hour that overlaps that local day,
                   {files} file(s), {capture_bytes} bytes{left_out}
- state.json       the learned map: zones, stays, labels and counts{state_note}
- quality.json     counts per zone for the day (periods, short periods, flips, how a zone was left, gaps, occupied seconds),
                   the same pooled over zones and over the last nights, and the app version

The frames and the state contain raw positions and where you live in the room. They are for you and the developer only.
The app keeps the newest {keep} daily folders and deletes older ones; it never deletes the folders on 'Forget all learned data':
delete them yourself. Nothing here is sent anywhere by the app.
"""


@dataclass(frozen=True)
class DebugExportResult:
    """``ok`` with the folder name, file count and bytes; or not ok with ``reason``: ``empty``, ``too_large``, ``exists`` or
    ``error`` (``error`` covers a missing or unwritable share folder, a link, a full disk)."""
    ok: bool
    reason: str = ""
    folder: str = ""
    files: int = 0
    bytes: int = 0
    left_out: int = 0
    pruned: int = 0


def _rename(src: Path, dst: Path) -> None:
    """``os.rename`` that tries again a few times on a ``PermissionError``: on Windows a virus scanner or the indexer can hold a
    folder that was just written for a moment (the app runs on Linux; this only keeps the tests and a Windows run reliable)."""
    for attempt in range(25):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if attempt == 24:
                raise
            time.sleep(min(0.25, 0.05 * (attempt + 1)))


def _regular(path: Path) -> Optional[int]:
    """The size of a regular file that is not a link, else None."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st.st_size if stat.S_ISREG(st.st_mode) else None


def _copy(src: Path, dst: Path, size: int, trim_lines: bool) -> int:
    """Copies at most ``size`` bytes (the size when it was listed: a file that grows meanwhile is cut there), never through a
    link; a capture file is cut after its last complete line. Returns the bytes written."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(src, flags)
    written = 0
    last_nl = 0
    with os.fdopen(fd, "rb") as fin, open(dst, "xb") as fout:
        left = size
        while left > 0:
            chunk = fin.read(min(CHUNK, left))
            if not chunk:
                break
            fout.write(chunk)
            if trim_lines:
                i = chunk.rfind(b"\n")
                if i >= 0:
                    last_nl = written + i + 1
            written += len(chunk)
            left -= len(chunk)
        if trim_lines and last_nl != written:
            fout.truncate(last_nl)
            written = last_nl
        fout.flush()
        os.fsync(fout.fileno())
    return written


def export_debug(data_dir, share_root=SHARE_ROOT, now_s: Optional[float] = None, *, max_bytes: int = MAX_BYTES,
                 keep: int = KEEP) -> DebugExportResult:
    """One export. Never raises: a failure is a result with ``ok`` False."""
    base = Path(share_root) / SHARE_SUBDIR
    tmp: Optional[Path] = None
    try:
        data = Path(data_dir)
        cap_dir = data / "capture"
        state_size = _regular(data / STATE_NAME)
        try:
            names = sorted((p for p in cap_dir.iterdir() if CAPTURE_FILE_RE.match(p.name)), reverse=True)
        except OSError:
            names = []
        caps = [(p, s) for p in names for s in (_regular(p),) if s is not None and s > 0]
        if not caps and state_size is None:
            return DebugExportResult(False, "empty")
        if state_size is not None and state_size > max_bytes:
            return DebugExportResult(False, "too_large")
        if not Path(share_root).is_dir():
            return DebugExportResult(False, "error")
        if base.is_symlink():
            return DebugExportResult(False, "error")
        base.mkdir(exist_ok=True)
        _remove_stale_tmp(base)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() if now_s is None else now_s))
        final = base / ("export-" + stamp)
        if final.exists() or final.is_symlink():
            return DebugExportResult(False, "exists")
        tmp = base / (TMP_PREFIX + stamp)
        tmp.mkdir()
        budget = max_bytes - (state_size or 0)
        files = left_out = cap_bytes = 0
        total = 0
        if state_size is not None:
            total += _copy(data / STATE_NAME, tmp / STATE_NAME, state_size, False)
            files += 1
        for path, size in caps:                       # newest first: the newest hours matter most
            if size > budget:
                left_out += 1
                continue
            got = _copy(path, tmp / path.name, size, True)
            budget -= size
            cap_bytes += got
            total += got
            files += 1
        n_caps = files - (1 if state_size is not None else 0)
        text = README.format(files=n_caps, capture_bytes=cap_bytes, keep=keep,
                             left_out=(" (%d older file(s) left out: the 100 MiB limit)" % left_out) if left_out else "",
                             state_note="" if state_size is not None else " (there was no state file)")
        (tmp / "README.txt").write_text(text, encoding="ascii", newline="\n")
        _rename(tmp, final)
        tmp = None
        pruned = _prune(base, keep)
        return DebugExportResult(True, "", final.name, files + 1, total, left_out, pruned)
    except Exception as exc:                          # a full disk, a missing folder, a permission error: counted, not raised
        log.error("debug export failed: %s", exc.__class__.__name__)
        return DebugExportResult(False, "error")
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _remove_stale_tmp(base: Path, prefix: str = TMP_PREFIX) -> None:
    try:
        for p in base.iterdir():
            if p.name.startswith(prefix) and p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def _prune(base: Path, keep: int, pattern=EXPORT_RE) -> int:
    """Deletes all but the newest ``keep`` folders of ``base`` whose name matches ``pattern`` (``export-*``, or the dates of
    ``daily/``), only real folders, never a link. Returns how many were deleted."""
    try:
        found = sorted(p for p in base.iterdir() if pattern.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
    except OSError:
        return 0
    n = 0
    for p in found[:max(0, len(found) - keep)]:
        shutil.rmtree(p, ignore_errors=True)
        n += 1
    return n


# ---------------------------------------------------------------- the daily export (0.7.3)
def capture_overlaps_day(name: str, day_ord: int, local) -> bool:
    """True when the hourly capture file ``capture-<UTC YYYYMMDD-HH>.jsonl`` overlaps the local day ``day_ord`` (a date ordinal):
    the hour starts or ends inside it. ``local`` is ``TimeModel.local``."""
    m = re.match(r"^capture-(\d{4})(\d{2})(\d{2})-(\d{2})\.jsonl$", name)
    if m is None:
        return False
    try:
        start = calendar.timegm((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), 0, 0))
    except (ValueError, OverflowError):
        return False
    return local(start * 1000).date_ord == day_ord or local((start + 3599) * 1000 + 999).date_ord == day_ord


def export_daily(data_dir, share_root, day_iso: str, day_ord: int, local, quality_json: bytes, *,
                 max_bytes: int = MAX_BYTES, keep: int = DAILY_KEEP) -> DebugExportResult:
    """One daily export of the local day ``day_iso`` (``YYYY-MM-DD``, ordinal ``day_ord``) into ``<share>/radar_zone_learner/daily/<day>``.
    Never raises. Reasons of a refusal: ``empty`` (no capture file for the day and no state), ``too_large``, ``exists`` (that day
    was exported already: the caller treats it as done) and ``error`` (no share folder, a link, a full disk, a bad date)."""
    base = Path(share_root) / SHARE_SUBDIR / DAILY_SUBDIR
    tmp: Optional[Path] = None
    try:
        if not isinstance(day_iso, str) or not DAILY_RE.fullmatch(day_iso):          # ``$`` would let a trailing newline through
            return DebugExportResult(False, "error")
        data = Path(data_dir)
        cap_dir = data / "capture"
        state_size = _regular(data / STATE_NAME)
        try:
            names = sorted((p for p in cap_dir.iterdir()
                            if CAPTURE_FILE_RE.match(p.name) and capture_overlaps_day(p.name, day_ord, local)), reverse=True)
        except OSError:
            names = []
        caps = [(p, s) for p in names for s in (_regular(p),) if s is not None and s > 0]
        if not caps and state_size is None:
            return DebugExportResult(False, "empty")
        if state_size is not None and state_size > max_bytes:
            return DebugExportResult(False, "too_large")
        root = Path(share_root)
        if not root.is_dir():
            return DebugExportResult(False, "error")
        top = root / SHARE_SUBDIR
        if top.is_symlink() or (top.exists() and not top.is_dir()):
            return DebugExportResult(False, "error")
        top.mkdir(exist_ok=True)
        if base.is_symlink() or (base.exists() and not base.is_dir()):
            return DebugExportResult(False, "error")
        base.mkdir(exist_ok=True)
        _remove_stale_tmp(base, TMP_DAILY_PREFIX)
        final = base / day_iso
        if final.exists() or final.is_symlink():
            return DebugExportResult(False, "exists")
        tmp = base / (TMP_DAILY_PREFIX + day_iso)
        tmp.mkdir()
        budget = max_bytes - (state_size or 0) - len(quality_json)
        files = left_out = cap_bytes = total = 0
        if state_size is not None:
            total += _copy(data / STATE_NAME, tmp / STATE_NAME, state_size, False)
            files += 1
        with open(tmp / QUALITY_NAME, "xb") as f:
            f.write(quality_json)
            f.flush()
            os.fsync(f.fileno())
        total += len(quality_json)
        files += 1
        for path, size in caps:                       # newest first
            if size > budget:
                left_out += 1
                continue
            got = _copy(path, tmp / path.name, size, True)
            budget -= size
            cap_bytes += got
            total += got
            files += 1
        n_caps = files - 1 - (1 if state_size is not None else 0)
        text = DAILY_README.format(day=day_iso, files=n_caps, capture_bytes=cap_bytes, keep=keep,
                                   left_out=(" (%d file(s) left out: the 100 MiB limit)" % left_out) if left_out else "",
                                   state_note="" if state_size is not None else " (there was no state file)")
        (tmp / "README.txt").write_text(text, encoding="ascii", newline="\n")
        _rename(tmp, final)
        tmp = None
        pruned = _prune(base, keep, DAILY_RE)
        return DebugExportResult(True, "", final.name, files + 1, total, left_out, pruned)
    except Exception as exc:
        log.error("daily export failed: %s", exc.__class__.__name__)
        return DebugExportResult(False, "error")
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
