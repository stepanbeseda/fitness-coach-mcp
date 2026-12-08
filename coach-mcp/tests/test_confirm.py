"""The automatic confirmation note (confirm.py): pure, exact catalogue literals."""

from __future__ import annotations

from typing import Any

import pytest

from coach_mcp import confirm
from coach_mcp.messages import texts


def session(sid: int, kind: str, status: str = "planned") -> dict[str, Any]:
    return {"id": sid, "type": kind, "status": status, "date": "2026-10-06"}


GARMIN_RUN = {"source": "garmin", "sport": "running", "count": 1, "distance_km": 5.05, "duration_min": 31.0}
HEVY = {"source": "hevy", "sport": "strength", "count": 1, "duration_min": 55.0, "sets": 12, "volume_kg": 4200.5}
COUNT_ONLY = {"source": "garmin", "sport": "cycling", "count": 1}


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "en",
            [
                "Confirmed automatically (Garmin): run, 5.05 km, 31 min.",
                "Confirmed automatically (Hevy): strength, 55 min, working sets 12, 4200.5 kg.",
                "Confirmed automatically (Garmin): ride.",
            ],
        ),
        (
            "cs",
            [
                "Automaticky potvrzeno (Garmin): běh, 5,05 km, 31 min.",
                "Automaticky potvrzeno (Hevy): síla, 55 min, pracovní série 12, 4200,5 kg.",
                "Automaticky potvrzeno (Garmin): kolo.",
            ],
        ),
    ],
)
def test_auto_note_literals(language, expected):
    t = texts(language)
    cases = [(session(12, "running"), GARMIN_RUN), (session(13, "strength"), HEVY), (session(15, "cycling"), COUNT_ONLY)]
    assert [confirm.auto_note(t, s, evidence) for s, evidence in cases] == expected


def test_auto_note_whole_distance_has_two_decimals_and_unknown_source_is_garmin():
    note = confirm.auto_note(texts("en"), session(12, "running"), {"source": "x", "distance_km": 5})
    assert note == "Confirmed automatically (Garmin): run, 5.00 km."


def test_auto_note_names_an_unknown_type_other():
    assert confirm.auto_note(texts("en"), session(15, "yoga-ish"), {"source": "garmin"}) == (
        "Confirmed automatically (Garmin): other."
    )
