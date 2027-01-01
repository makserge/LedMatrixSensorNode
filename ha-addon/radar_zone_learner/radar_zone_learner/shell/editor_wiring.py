"""Builds the editor's objects and connects the parts (FROZEN). Called once by ``service.main`` before the service starts."""
from __future__ import annotations

import json
import logging
import os
import time

from ..core.maplearn import MapLearning
from ..core.types import APP_VERSION
from .actions import ActionRunner
from .api_actions import ActionsApi
from .api_map import MapApi
from .api_room import RoomApi
from .editor_http import EditorHttp
from .haapi import HaApi
from .persistence import atomic_write
from .roomlayer import RoomLayer
from .roomstore import RoomStore
from .workercall import WorkerCaller

log = logging.getLogger("radar_zone_learner.editor")

LEARN_FILE = "learn.json"


def take_token(environ=None):
    """The Supervisor's token, removed from the environment."""
    env = os.environ if environ is None else environ
    token = env.pop("SUPERVISOR_TOKEN", None)
    env.pop("HASSIO_TOKEN", None)
    return token or None


def wire_editor(layer, mqtt, events, settings, time_model, *, token=None, api=None,
                clock_ms=lambda: time.time_ns() // 1_000_000, monotonic=time.monotonic) -> EditorHttp:
    folder = settings.data_dir / "map"

    def load_learn():
        try:
            data = json.loads((folder / LEARN_FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("%s cannot be read: learning about the map starts again", LEARN_FILE)
            return None
        return data if isinstance(data, dict) else None

    def save_learn(data: dict) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / LEARN_FILE, json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8"))

    call = WorkerCaller(events)
    api = api if api is not None else HaApi(token)
    learning = MapLearning(time_model, load_learn, save_learn)
    runner = ActionRunner(api, time_model, settings.data_dir, clock_ms=clock_ms, monotonic=monotonic)
    layer.attach_map(runner, learning, mqtt)
    actions_api = ActionsApi(runner, learning, api, settings, call)
    room = RoomLayer(api, call, events, time_model, RoomStore(settings.data_dir), clock_ms=clock_ms, monotonic=monotonic,
                     node_prefix=layer.node_prefix)
    layer.attach_room(room)
    actions_api.room_lamps = room.lamps_in_control
    api.on_call = room.zone_call
    room_api = RoomApi(room, api, call, taken=[t for t, _ in layer.topics.subscriptions()], clock_ms=clock_ms)
    map_api = MapApi(layer, settings, actions_api, call)
    layer.remote_zone = map_api.remote_zone
    return EditorHttp(map_api, actions_api, APP_VERSION, clock_ms=clock_ms, room_api=room_api)
