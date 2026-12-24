"""Client of Home Assistant's REST API through the Supervisor (part B). Never on the worker thread; stdlib ``urllib`` only.

The token is given once by the wiring and is never logged, never in an exception text and never in an answer to the browser.
"""
from __future__ import annotations

from typing import Optional

BASE_URL = "http://supervisor/core/api"


class HaError(Exception):
    """``text`` is English and fit for the page. ``kind``: "no_access" (no token, 401, 403), "unreachable" (worth another try),
    "refused" (Home Assistant answered with an error)."""

    def __init__(self, kind: str, text: str) -> None:
        super().__init__(text)
        self.kind = kind
        self.text = text


class HaApi:
    def __init__(self, token: Optional[str], base_url: str = BASE_URL) -> None:
        self._token = token
        self.base_url = base_url

    @property
    def available(self) -> bool:
        return bool(self._token)

    def catalog(self, fresh: bool = False) -> dict:
        """The body of ``GET api/catalog``; cached for 60 s."""
        raise NotImplementedError

    def states(self, entity_ids) -> dict:
        """entity id -> state text, for the conditions; a missing one is left out."""
        raise NotImplementedError

    def render(self, template: str, variables: dict) -> str:
        raise NotImplementedError

    def call(self, service: str, target: dict, data: dict) -> None:
        raise NotImplementedError
