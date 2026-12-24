"""The files of the map: pictures from anywhere, atomic saves, backups, damaged files."""
import json
import struct
import unittest
import zlib
from pathlib import Path
from unittest import mock

from radar_zone_learner.shell import mapstore
from radar_zone_learner.shell.mapstore import MapStore, PictureError, clean_png
from tests._tmp import tmpdir
from tests.editor_fixtures import example_map, example_png


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(w=20, h=10, color=2, depth=8, lace=0, raw=None, extra=(), pal=None, trns=None, idat=None):
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color, 1)
    raw = raw if raw is not None else b"".join(b"\0" + bytes(w * ch) for _ in range(h))
    parts = [chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, lace))] + [chunk(k, d) for k, d in extra]
    parts += [chunk(b"PLTE", pal)] if pal else []
    parts += [chunk(b"tRNS", trns)] if trns else []
    parts += [chunk(b"IDAT", d) for d in (idat or [zlib.compress(raw)])]
    return b"\x89PNG\r\n\x1a\n" + b"".join(parts) + chunk(b"IEND", b"")


class PictureTest(unittest.TestCase):
    def bad(self, data, words):
        with self.assertRaises(PictureError) as c:
            clean_png(data)
        self.assertIn(words, str(c.exception))

    def test_every_form_a_page_makes(self):
        for color, more in ((0, {}), (2, {}), (3, {"pal": b"\1\2\3" * 4, "trns": b"\0\1"}), (4, {}), (6, {})):
            out, w, h = clean_png(png(color=color, **more))
            self.assertEqual((w, h), (20, 10))
            self.assertEqual(clean_png(out), (out, 20, 10))
        z = zlib.compress(bytes(61 * 10))
        self.assertEqual(clean_png(png(idat=[z[:3], b"", z[3:]]))[1:], (20, 10))
        self.assertEqual(clean_png(example_png())[1:], (640, 440))

    def test_a_large_picture_that_packs_well(self):
        out, w, h = clean_png(png(4000, 4000, 3, pal=b"\1\2\3"))
        self.assertEqual((w, h), (4000, 4000))

    def test_nothing_but_the_picture_is_kept(self):
        data = png(extra=[(b"tEXt", b"GPS\0somewhere"), (b"eXIf", b"camera")]) + b"<script>trailer"
        out = clean_png(data)[0]
        for w in (b"somewhere", b"camera", b"script"):
            self.assertNotIn(w, out)

    def test_refused(self):
        good = png()
        self.bad(b"GIF89a" + good, "not a PNG")
        self.bad(good[:-20], "damaged")
        self.bad(good[:45] + b"\x55" + good[46:], "damaged")
        self.bad(png(4001, 2), "at most 4000")
        self.bad(png(0, 2), "at most")
        self.bad(png(depth=16), "unusual")
        self.bad(png(lace=1), "unusual")
        self.bad(png(extra=[(b"ABCD", b"")]), "unusual")
        self.bad(png(color=3), "damaged")                                       # no palette
        self.bad(png(color=6, trns=b"\0"), "damaged")
        self.bad(png(raw=bytes(61 * 10 - 1)), "damaged")
        self.bad(png(raw=bytes(61 * 10 + 1)), "damaged")
        self.bad(png(raw=(b"\0" + bytes(60)) * 9 + b"\7" + bytes(60)), "damaged")                 # a filter there is not
        self.bad(png(idat=[b"no zlib data"]), "damaged")
        self.bad(png(idat=[zlib.compress(bytes(610))[:-5]]), "damaged")
        with mock.patch.object(mapstore, "MAX_PICTURE_BYTES", 10):
            self.bad(good, "too large")

    def test_a_bomb_is_stopped_early(self):
        bomb = png(20, 10, idat=[zlib.compress(bytes(200_000_000), 9)])
        real, seen = zlib.decompressobj, []

        class Count:
            def __init__(self):
                self.z = real()

            def decompress(self, d, n):
                out = self.z.decompress(d, n)
                seen.append(len(out))
                return out

            def __getattr__(self, k):
                return getattr(self.z, k)
        with mock.patch.object(mapstore.zlib, "decompressobj", Count):
            self.bad(bomb, "damaged")
        self.assertLess(sum(seen), 1_000_000)


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.st = MapStore(self.root)

    def doc(self, rev, **kw):
        return dict(example_map(), rev=rev, **kw)

    def names(self):
        return sorted(p.name for p in (self.root / "map").iterdir())

    def test_nothing_there(self):
        self.assertIsNone(self.st.load())
        self.assertIsNone(self.st.picture(None))
        self.assertEqual(self.st.load_sources(), {})
        self.assertFalse((self.root / "map").exists())

    def test_backups_are_kept_five_deep(self):
        for rev in range(1, 10):
            self.st.save(self.doc(rev))
        self.assertEqual(self.names(), ["map.json"] + ["map.json.bak-%d" % n for n in range(4, 9)])
        self.assertEqual(MapStore(self.root).load(), self.doc(9))

    def test_a_damaged_map_is_kept_aside_and_the_newest_good_backup_used(self):
        for rev in (1, 2, 3):
            self.st.save(self.doc(rev))
        d = self.root / "map"
        (d / "map.json").write_text("{", encoding="utf-8")
        (d / "map.json.bak-2").write_text("[]", encoding="utf-8")
        with self.assertLogs("radar_zone_learner.map"):
            self.assertEqual(MapStore(self.root).load()["rev"], 1)
        self.assertIn("map.json.corrupt-1", self.names())

    def test_the_check_decides_what_is_good(self):
        for rev in (1, 2):
            self.st.save(self.doc(rev))
        with self.assertLogs("radar_zone_learner.map"):
            self.assertEqual(MapStore(self.root).load(lambda d: d if d["rev"] == 1 else None)["rev"], 1)
        (self.root / "map" / "map.json.bak-1").unlink()
        self.st.save(self.doc(5))
        with self.assertLogs("radar_zone_learner.map"):
            self.assertIsNone(MapStore(self.root).load(lambda d: None))

    def test_a_picture_waits_for_the_save_that_names_it(self):
        a = self.st.stage_picture(png(20, 10))
        self.st.save(self.doc(1, picture={"sha": a["sha"]}))
        b = self.st.stage_picture(png(30, 10))
        self.assertNotEqual(a["sha"], b["sha"])
        self.assertEqual((self.st.picture_size(a["sha"]), self.st.picture_size(b["sha"]), self.st.picture_size("x")), ((20, 10), (30, 10), None))
        self.assertEqual(mapstore.sha_of(self.st.picture(None)), a["sha"])
        self.assertEqual(mapstore.sha_of(self.st.picture(b["sha"])), b["sha"])
        self.st.save(self.doc(2, picture={"sha": a["sha"]}))                     # the page was closed without saving
        self.assertEqual(mapstore.sha_of(MapStore(self.root).picture(None)), a["sha"])
        self.st.save(self.doc(3, picture={"sha": b["sha"]}))
        self.assertEqual(mapstore.sha_of(self.st.picture(None)), b["sha"])
        self.assertNotIn("picture.staged.png", self.names())

    def test_a_stop_between_the_two_writes_is_made_good_at_the_start(self):
        a = self.st.stage_picture(png(20, 10))
        with mock.patch.object(MapStore, "_take_staged"):
            self.st.save(self.doc(1, picture={"sha": a["sha"]}))
        self.assertFalse((self.root / "map" / "picture.png").exists())
        st = MapStore(self.root)
        st.load()
        self.assertEqual(mapstore.sha_of(st.picture(None)), a["sha"])

    def test_delete_leaves_only_what_is_part_bs(self):
        self.st.stage_picture(png())
        for rev in (1, 2):
            self.st.save(self.doc(rev))
        self.st.save_sources({"schema": 1})
        (self.root / "map" / "learn.json").write_text("{}")
        self.st.delete()
        self.assertEqual(self.names(), ["learn.json"])

    def test_a_failed_write_keeps_the_old_map(self):
        self.st.save(self.doc(1))
        real = mapstore.atomic_write

        def full(path, data):
            if path.name == "map.json":
                raise OSError("disk full")
            real(path, data)
        with mock.patch.object(mapstore, "atomic_write", full), self.assertRaises(OSError):
            self.st.save(self.doc(2))
        self.assertEqual(json.loads((self.root / "map" / "map.json").read_text())["rev"], 1)


if __name__ == "__main__":
    unittest.main()
