"""Gym equipment (equipment.py): what a Hevy title names and the check against the athlete's profile. Pure."""

from __future__ import annotations

import pytest

from coach_mcp import equipment
from coach_mcp.equipment import BODYWEIGHT, CATALOGUE, check, equipment_of, normalize


@pytest.mark.parametrize(
    ("title", "key"),
    [
        # the last group in parentheses (titles as hevy-mcp returns them)
        ("Bicep Curl (Barbell)", "barbell"),
        ("Hammer Curl (Dumbbell)", "dumbbell"),
        ("Lat Pulldown - Close Grip (Cable)", "cable"),
        ("Preacher Curl (Machine)", "machine"),
        ("Bicep Curl (Suspension)", "suspension"),
        ("Hammer Curl (Band)", "band"),
        ("Squat (Smith Machine)", "smith_machine"),
        ("Front Raise (Plate)", "plate"),
        ("Goblet Squat (Kettlebell)", "kettlebell"),
        ("Squat (Bodyweight)", BODYWEIGHT),
        ("  bench   press (BARBELL)  ", "barbell"),  # case and spacing do not matter
        # no suffix: one equipment word in the title
        ("Kettlebell Curl", "kettlebell"),
        ("Plate Curl", "plate"),
        ("Rope Cable Curl", "cable"),
        ("Band Pullaparts", "band"),
        ("Smith Machine Squat", "smith_machine"),  # not "machine"
        ("Dumbbells Row", "dumbbell"),
        # a suffix that is no equipment falls back to the words
        ("Pull Up (Weighted)", None),
        ("Cable Crunch (Kneeling)", "cable"),
        # nothing named, or two things named: unknown, never a guess
        ("Concentration Curl", None),
        ("EZ Bar Biceps Curl", None),
        ("Pull Up", None),
        ("Dumbbell Press on Machine", None),
        ("Bandit Walk", None),  # "band" only as a whole word
        ("", None),
    ],
)
def test_equipment_of(title, key):
    assert equipment_of(title) == key


def test_a_known_suffix_wins_over_words_in_the_title():
    assert equipment_of("Cable Style Row (Machine)") == "machine"


def test_every_catalogue_key_can_be_named_and_bodyweight_is_not_in_the_catalogue():
    named = {equipment_of(f"Exercise ({key.replace('_', ' ')})") for key in CATALOGUE}
    assert named == set(CATALOGUE)
    assert BODYWEIGHT not in CATALOGUE
    assert set(equipment._SUFFIXES.values()) == {*CATALOGUE, BODYWEIGHT}
    assert {key for _, key in equipment._WORDS} == {*CATALOGUE, BODYWEIGHT}


def test_normalize_orders_and_deduplicates():
    assert normalize(["machine", "barbell", "machine"]) == ["barbell", "machine"]
    assert normalize([]) == []
    with pytest.raises(ValueError, match="unknown equipment: bodyweight, rings"):
        normalize(["barbell", "rings", "bodyweight"])


TITLES = ["Bench Press (Barbell)", "Leg Press (Machine)", "Pull Up", "Push Up (Bodyweight)"]


def test_check_against_a_profile():
    assert check(TITLES, ["barbell", "dumbbell"]) == [
        {"title": "Bench Press (Barbell)", "equipment": "barbell", "allowed": True},
        {"title": "Leg Press (Machine)", "equipment": "machine", "allowed": False, "reason": "not_available"},
        {"title": "Pull Up", "equipment": None, "allowed": None, "reason": "unknown_equipment"},
        {"title": "Push Up (Bodyweight)", "equipment": "bodyweight", "allowed": True},
    ]


def test_check_with_an_empty_profile_allows_only_bodyweight():
    assert [e["allowed"] for e in check(TITLES, [])] == [False, False, None, True]


def test_check_without_a_profile_knows_nothing_but_bodyweight():
    out = check(TITLES, None)
    assert [e["allowed"] for e in out] == [None, None, None, True]
    assert [e.get("reason") for e in out] == ["equipment_not_set"] * 3 + [None]
    assert [e["equipment"] for e in out] == ["barbell", "machine", None, "bodyweight"]  # still named


def test_the_tool_schema_offers_exactly_the_catalogue():
    from typing import get_args

    from coach_mcp.server import EquipmentKey

    assert get_args(EquipmentKey) == CATALOGUE
