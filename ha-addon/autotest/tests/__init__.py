"""Tests of the HA-side autotest (stdlib unittest, no broker, no paho needed).

    python -I -B -m unittest discover -s ha-addon/autotest/tests -t ha-addon/autotest

The package is called ``tests`` like the add-on's own test package, whose harness (``tests.p7s_harness``, ``tests.fakes``) the
in-process add-on (``inproc.py``) reuses. Both must be importable under that one name, so this package also looks into the
add-on's ``tests`` folder (read-only): ``__path__`` is extended. The file names here start with ``test_at_`` so that they never
shadow a module of the add-on's folder.
"""
from pathlib import Path

_ADDON_TESTS = Path(__file__).resolve().parents[2] / "radar_zone_learner" / "tests"
if _ADDON_TESTS.is_dir() and str(_ADDON_TESTS) not in __path__:
    __path__.append(str(_ADDON_TESTS))
