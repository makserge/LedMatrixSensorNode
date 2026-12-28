"""The borders between the three parts of the room light (``docs/ROOM_LIGHT_CONTRACT.md``)."""
import inspect
import re
import unittest
from pathlib import Path

from radar_zone_learner.core import roomsettings
from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.roomlight import RoomLight
from radar_zone_learner.core.source_ld2454 import Ld2454Source
from radar_zone_learner.shell import editor_http
from radar_zone_learner.shell.api_room import RoomApi
from radar_zone_learner.shell.haapi import HaApi
from radar_zone_learner.shell.hastream import HaStream
from radar_zone_learner.shell.lampdrive import LampDrive
from radar_zone_learner.shell.roomlayer import RoomLayer
from radar_zone_learner.shell.roomstore import RoomStore
from tests.room_fixtures import FakeRoomApi, example_room

ADDON = Path(__file__).resolve().parents[1]
TEXT = (ADDON / "docs" / "ROOM_LIGHT_CONTRACT.md").read_text(encoding="utf-8")


def public(cls) -> dict:
    return {n: m for n, m in vars(cls).items() if not n.startswith("_") and inspect.isfunction(m)}


def names(fn) -> list:
    return [p for p in inspect.signature(fn).parameters if p != "self"]


class ContractTest(unittest.TestCase):
    def test_every_file_has_one_owner_and_exists(self):
        table = TEXT.split("<!-- ownership -->")[1].split("<!-- /ownership -->")[0]
        rows = re.findall(r"^\| `([^`]+)` \| (core|shell|page|frozen) \|$", table, re.M)
        self.assertEqual(len(rows), table.count("\n| `"))
        files = [f for f, _ in rows]
        self.assertEqual(len(files), len(set(files)))
        for f in files:
            self.assertTrue((ADDON / f.replace("app/", "radar_zone_learner/", 1)).is_file(), f)

    def test_the_ports(self):
        for port, classes in ((R.RoomCore, (RoomLight,)), (R.LampPort, (LampDrive,)), (R.RoomPort, (RoomLayer, R.NullRoom))):
            self.assertTrue(public(port))
            for name, m in public(port).items():
                for cls in classes:
                    self.assertEqual(names(getattr(cls, name)), names(m), (cls.__name__, name))

    def test_the_other_interfaces(self):
        for fn, want in ((roomsettings.validate, ["raw", "doc"]), (roomsettings.load, ["raw"]), (roomsettings.to_json, ["s"]), (roomsettings.defaults, []),
                         (roomsettings.areas, ["s", "doc"]), (roomsettings.find_uses, ["doc", "entity_ids", "catalog"]),
                         (Ld2454Source.sights, ["now_ms"]), (Ld2454Source.quick, ["payload", "recv_ms"]),
                         (HaApi.call, ["service", "target", "data", "watched"]), (HaApi.states_full, ["entity_ids"]),
                         (HaApi.open_stream, ["path", "read_timeout_s"]), (HaStream.watch, ["roles", "light"]), (HaStream.resync, []),
                         (LampDrive.abilities, ["role", "attributes"]), (RoomStore.save_settings, ["data"]), (RoomStore.put_state, ["make"]),
                         (RoomStore.append, ["lines"]), (RoomStore.tail, ["n"]), (RoomStore.stop, ["last_state"]),
                         (RoomLayer.apply, ["raw", "base_rev", "uses"]), (RoomLayer.release, ["role"]), (RoomLayer.lamps_in_control, [])):
            self.assertEqual(names(fn), want, fn.__qualname__)

    def test_the_rules_are_those_of_the_table(self):
        part = TEXT.split("### 7.5 The table")[1].split("### 7.6")[0]
        rows = re.findall(r"^\| ([A-Z][0-9]+(?:, [A-Z][0-9]+)*) \|", part, re.M)
        self.assertEqual({r for row in rows for r in row.split(", ")}, set(R.RULES))

    def test_the_answers(self):
        body = example_room()
        self.assertEqual((set(body), set(body["settings"]), set(body["defaults"]), set(body["live"])),
                         (set(R.ROOM_KEYS), set(R.SETTINGS_KEYS), set(R.SETTINGS_KEYS), set(R.LIVE_KEYS)))
        self.assertEqual(body["defaults"], roomsettings.defaults())
        self.assertEqual(set(public(RoomApi)), set(public(FakeRoomApi)))

    def test_the_routes(self):
        routes = re.findall(r"^\| `(GET|POST) (api/room[a-z/]*)", TEXT, re.M)
        self.assertEqual({p for m, p in routes if m == "GET"}, {p for p in editor_http.GET_ROUTES if p.startswith("api/room")})
        self.assertEqual({p for m, p in routes if m == "POST"}, {p for p in editor_http.POST_ROUTES if p.startswith("api/room")})


if __name__ == "__main__":
    unittest.main()
