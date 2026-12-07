"""Gym equipment: the catalogue, the equipment an exercise title names and the check against the athlete's profile.

Pure: no I/O, no clock. hevy-mcp's exercise templates carry no equipment field, but Hevy names the equipment in the
title, almost always as the last group in parentheses ("Lat Pulldown (Cable)") and sometimes as a word ("Kettlebell
Curl"). ``equipment_of`` reads only that: a title that names no equipment, or names two, gives None (unknown), never a
guess. ``bodyweight`` needs nothing and is always allowed; it is not part of the catalogue the athlete picks from.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

# What the athlete can pick, in display order. Finer things (which machines, how heavy the dumbbells go, a pull-up
# bar, an EZ bar) belong to the profile's free-text details: no title names them reliably.
CATALOGUE: tuple[str, ...] = (
    "barbell",
    "dumbbell",
    "kettlebell",
    "cable",
    "machine",
    "smith_machine",
    "plate",
    "band",
    "suspension",
)
BODYWEIGHT = "bodyweight"

# The last parenthesised group of a title, lower case -> key.
_SUFFIXES: Mapping[str, str] = {
    "barbell": "barbell",
    "dumbbell": "dumbbell",
    "dumbbells": "dumbbell",
    "kettlebell": "kettlebell",
    "cable": "cable",
    "machine": "machine",
    "smith machine": "smith_machine",
    "smith": "smith_machine",
    "plate": "plate",
    "band": "band",
    "resistance band": "band",
    "suspension": "suspension",
    "trx": "suspension",
    "bodyweight": BODYWEIGHT,
}
# Whole words anywhere in a title without a known suffix. "smith machine" is taken out before "machine" is looked for.
_WORDS: tuple[tuple[str, str], ...] = (
    ("smith machine", "smith_machine"),
    ("barbell", "barbell"),
    ("dumbbell", "dumbbell"),
    ("kettlebell", "kettlebell"),
    ("cable", "cable"),
    ("machine", "machine"),
    ("plate", "plate"),
    ("band", "band"),
    ("suspension", "suspension"),
    ("trx", "suspension"),
    ("bodyweight", BODYWEIGHT),
)
_SUFFIX_RE = re.compile(r"\(([^()]*)\)\s*$")
_WS = re.compile(r"\s+")


def equipment_of(title: str) -> str | None:
    """The catalogue key (or ``bodyweight``) the title names; None when it names none or more than one."""
    text = _WS.sub(" ", title).strip().lower()
    match = _SUFFIX_RE.search(text)
    if match is not None:
        key = _SUFFIXES.get(match.group(1).strip())
        if key is not None:
            return key
    found: set[str] = set()
    for word, key in _WORDS:
        pattern = rf"(?<![a-z]){re.escape(word)}s?(?![a-z])"
        if re.search(pattern, text):
            found.add(key)
            text = re.sub(pattern, " ", text)
    return found.pop() if len(found) == 1 else None


def normalize(available: Collection[str]) -> list[str]:
    """The chosen keys once each, in catalogue order; raises ValueError for a key outside the catalogue."""
    unknown = sorted(set(available) - set(CATALOGUE))
    if unknown:
        raise ValueError(f"unknown equipment: {', '.join(unknown)}")
    return [key for key in CATALOGUE if key in available]


def check(titles: Sequence[str], available: Collection[str] | None) -> list[dict[str, Any]]:
    """Per title: the equipment it names and whether the athlete has it.

    ``available`` None: no profile is stored yet. ``allowed`` is True, False or None (cannot be told), and a value
    other than True comes with a reason: ``not_available``, ``unknown_equipment`` or ``equipment_not_set``.
    """
    out: list[dict[str, Any]] = []
    for title in titles:
        key = equipment_of(title)
        entry: dict[str, Any] = {"title": title, "equipment": key}
        if key == BODYWEIGHT:
            entry["allowed"] = True
        elif available is None:
            entry.update(allowed=None, reason="equipment_not_set")
        elif key is None:
            entry.update(allowed=None, reason="unknown_equipment")
        elif key in available:
            entry["allowed"] = True
        else:
            entry.update(allowed=False, reason="not_available")
        out.append(entry)
    return out
