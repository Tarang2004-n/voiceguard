"""Common detector interface."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from voiceguard.models.events import CallEvent
from voiceguard.models.findings import Signal


@runtime_checkable
class Detector(Protocol):
    name: str
    version: str

    def detect(self, events: Sequence[CallEvent]) -> list[Signal]:
        """Return signals for the given ordered events. Must be deterministic and side-effect free."""
        ...
