"""Shared bounds and errors for both capture formats."""
from typing import Any

MAX_SNAPSHOTS = 1000
MAX_ENTITIES = 2000


class ReplayError(ValueError):
    """Invalid or contradictory capture, not a transit service incident."""


def obj(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReplayError(f"{field} must be an object")
    return value
