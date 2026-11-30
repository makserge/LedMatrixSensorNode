"""Platform-independent digests of simulated worlds (0.7.3).

The replay world is generated with ``random.Random`` and math functions. The last bit of a float differs between platforms (the C
library behind ``math.sin``, ``math.exp`` and ``random.gauss`` is not the same on Windows, Linux and macOS, nor between Python builds),
so a sha256 of ``json.dumps`` of the raw values pinned on one machine failed on another (the 0.7.2 report: two digest tests failed on
Linux). Rounding every float to ``DECIMALS`` places before hashing removes that difference (checked: Windows Python 3.12 and Linux
Python 3.13 give the same digest for every pinned world; 6 and 4 places agree), and still changes whenever a world really changes.
"""
import hashlib
import json

DECIMALS = 6


def canon(obj, nd: int = DECIMALS):
    """``obj`` with every float rounded to ``nd`` places (tuples become lists, as json.dumps writes them)."""
    if isinstance(obj, float):
        return round(obj, nd)
    if isinstance(obj, dict):
        return {k: canon(v, nd) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [canon(v, nd) for v in obj]
    return obj


def digest(obj, nd: int = DECIMALS) -> str:
    return hashlib.sha256(json.dumps(canon(obj, nd), sort_keys=True).encode()).hexdigest()
