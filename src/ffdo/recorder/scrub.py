"""Strips identities from anything about to be recorded.

Recordings are meant to be downloaded and shared for later analysis, so who
the league members are must never reach the file.
"""

from __future__ import annotations

import re
from typing import Any

_DROPPED_KEYS = frozenset({
    "user_id", "owner_id", "co_owners", "picked_by", "creator", "creators",
    "consenter_ids", "offering_user_id", "nominating_user_id", "display_name",
    "username", "team_name", "via_team_name", "avatar", "swid", "SWID",
    "espn_s2", "members", "owners", "primaryOwner", "memberId",
})

# ESPN's SWID is a GUID and turns up inside URLs and error text.
_GUID = re.compile(r"\{?[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}?")


def scrub(value: Any) -> Any:
    """A JSON-ready copy of `value` without identity keys or GUIDs."""
    if isinstance(value, dict):
        return {scrub(str(k)): scrub(v) for k, v in value.items()
                if str(k) not in _DROPPED_KEYS}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return _GUID.sub("removed", value)
    return value
