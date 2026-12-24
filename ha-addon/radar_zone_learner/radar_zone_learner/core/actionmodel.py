"""Lists of actions: structure, limits, conditions (part B). Pure: the catalogue is handed in."""
from __future__ import annotations

from typing import Mapping, Optional

BLOCKED = ("homeassistant.stop", "homeassistant.restart", "hassio.*", "backup.*", "recorder.purge*", "shell_command.*", "python_script.*")


def validate_zone(zone: dict, old: Optional[dict], catalog: Optional[dict], allow_system: bool, path: str) -> tuple:
    """(clean values of ``enter``, ``leave`` and ``on_sensor_loss`` as one dict, [Issue]). Never raises for any JSON value.

    ``catalog`` None = Home Assistant could not be asked: a list that is the same as in ``old`` passes, a changed one is an error
    (code "no_catalog"). ``allow_system`` False: a service of ``BLOCKED`` is an error."""
    raise NotImplementedError


def validate_list(steps: object, conditions: object, catalog: Optional[dict], allow_system: bool, path: str) -> tuple:
    """(clean steps, clean conditions, [Issue])."""
    raise NotImplementedError


def conditions_hold(conditions: list, minute_of_day: int, states: Mapping[str, str]) -> tuple:
    """(True | False, English reason). A state that is not in ``states`` is False."""
    raise NotImplementedError


def describe_step(step: dict, catalog: Optional[dict]) -> str:
    """'Light: Turn on (Floor lamp)' or 'Wait 10 minutes'."""
    raise NotImplementedError
