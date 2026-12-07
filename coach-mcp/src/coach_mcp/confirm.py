"""The note of an automatic confirmation (``COACH_AUTO_CONFIRM_MATCHED``, written by the nightly history job).

Pure: no I/O, no clock. Everything the note says is rendered from the store and the catalogue.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .briefing import _type_name, fmt, fmt_ratio
from .messages import Texts

_SOURCES = {"garmin": "Garmin", "hevy": "Hevy"}  # proper nouns, not catalogue text


def auto_note(t: Texts, session: Mapping[str, Any], evidence: Mapping[str, Any]) -> str:
    """t.auto_confirmed with the source and the evidence: the session's type name, then distance, duration, working
    sets and volume, each only when the evidence has it."""
    sep = t.decimal_separator
    parts = [_type_name(t, session.get("type"))]
    if "distance_km" in evidence:
        parts.append(f"{fmt_ratio(evidence['distance_km'], sep)} km")
    if "duration_min" in evidence:
        parts.append(f"{fmt(evidence['duration_min'], sep)} min")
    if "sets" in evidence:
        parts.append(t.evidence_sets.format(sets=evidence["sets"]))
    if "volume_kg" in evidence:
        parts.append(f"{fmt(evidence['volume_kg'], sep)} kg")
    source = _SOURCES.get(str(evidence.get("source")), "Garmin")
    return t.auto_confirmed.format(source=source, evidence=", ".join(parts))
