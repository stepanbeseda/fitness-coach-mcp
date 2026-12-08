"""Exercise rotation (rotation.py): runs, change_due, resting exercises and the equipment check, from view values."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from conftest import TODAY, call_tool, payload, running_client
from view_values import FakeHistory

from coach_mcp.rotation import GAP_DAYS, get_exercise_rotation

# TODAY is 2026-10-07 (a Wednesday); the default window of 16 weeks starts 2026-06-18.


def d(text: str) -> date:
    return date.fromisoformat(text)


def weekly(history: FakeHistory, tid: str, title: str | None, group: str, first: str, count: int, step: int = 7) -> None:
    for n in range(count):
        history.lift(d(first) + timedelta(days=step * n), tid, 3, 1000.0, group=group, title=title)


def rot(store, history, **kwargs: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"weeks": 16, "block_weeks": 6, "pause_weeks": 4}
    return get_exercise_rotation(store, TODAY, history=history, **{**args, **kwargs})


def by_id(out: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["template_id"]: e for e in out["exercises"]}


@pytest.fixture
def history() -> FakeHistory:
    return FakeHistory()


@pytest.fixture
def synced(history):
    history.cover(date(2026, 5, 1), TODAY - timedelta(days=1))
    return history


def test_no_history_yet(store, history):
    out = rot(store, history)
    assert out["available"] is False and out["coverage"] is None
    assert out["exercises"] == [] and out["muscle_groups"] == {}
    assert (out["start"], out["end"], out["block_weeks"], out["pause_weeks"]) == ("2026-06-18", "2026-10-07", 6, 4)


def test_a_run_of_a_block_is_due_and_a_short_one_is_not(store, synced):
    weekly(synced, "CURL", "Bicep Curl (Dumbbell)", "biceps", "2026-08-31", 6)  # 31 Aug .. 5 Oct: 6 weeks
    weekly(synced, "HAMMER", "Hammer Curl (Dumbbell)", "biceps", "2026-09-21", 3)  # 21 Sep .. 5 Oct: 3 weeks
    out = rot(store, synced)
    assert out["available"] is True and out["coverage"] == {"from": "2026-05-01", "through": "2026-10-06"}
    assert ("strength", date(2026, 6, 18), TODAY) in synced.calls
    assert [e["template_id"] for e in out["exercises"]] == ["CURL", "HAMMER"]  # the longest run first
    curl, hammer = out["exercises"]
    assert curl == {
        "template_id": "CURL",
        "title": "Bicep Curl (Dumbbell)",
        "muscle_group": "biceps",
        "equipment": "dumbbell",
        "allowed": None,
        "reason": "equipment_not_set",
        "sessions": 6,
        "last_date": "2026-10-05",
        "status": "in_use",
        "run_start": "2026-08-31",
        "run_weeks": 6,
        "run_open": False,
        "change_due": True,
    }
    assert (hammer["run_weeks"], hammer["change_due"]) == (3, False)
    assert out["equipment_set"] is False
    assert out["muscle_groups"] == {
        "biceps": {
            "in_use": ["Bicep Curl (Dumbbell)", "Hammer Curl (Dumbbell)"],
            "change_due": ["Bicep Curl (Dumbbell)"],
            "can_return": [],
        }
    }
    assert rot(store, synced, block_weeks=7)["exercises"][0]["change_due"] is False


def test_a_missed_week_keeps_the_run_and_a_longer_gap_starts_a_new_one(store, synced):
    for day in ("2026-08-03", "2026-08-10", "2026-08-24", "2026-09-07", "2026-09-28", "2026-10-05"):
        synced.lift(d(day), "ROW", 3, 1000.0, group="lats", title="Seated Row (Cable)")
    row = by_id(rot(store, synced))["ROW"]
    # 7 Sep -> 28 Sep is 21 days: the run starts again on 28 Sep; 10 -> 24 Aug (14 days) would not have ended one
    assert GAP_DAYS == 14
    assert (row["status"], row["run_start"], row["run_weeks"], row["sessions"]) == ("in_use", "2026-09-28", 2, 6)
    synced.lift(d("2026-09-21"), "ROW", 3, 1000.0, group="lats", title="Seated Row (Cable)")  # closes the gap
    row = by_id(rot(store, synced))["ROW"]
    assert (row["run_start"], row["run_weeks"], row["change_due"]) == ("2026-08-03", 10, True)


def test_resting_exercises_and_when_they_can_return(store, synced):
    weekly(synced, "OLD", "Leg Extension (Machine)", "quadriceps", "2026-07-06", 4)  # last 27 Jul: 10 weeks ago
    weekly(synced, "RECENT", "Leg Press (Machine)", "quadriceps", "2026-09-07", 2)  # last 14 Sep: 23 days ago
    weekly(synced, "EDGE", "Squat (Barbell)", "quadriceps", "2026-09-23", 1)  # 14 days ago: still in use
    out = rot(store, synced)
    got = by_id(out)
    assert got["EDGE"]["status"] == "in_use" and got["EDGE"]["run_weeks"] == 1
    assert got["RECENT"] == {
        "template_id": "RECENT",
        "title": "Leg Press (Machine)",
        "muscle_group": "quadriceps",
        "equipment": "machine",
        "allowed": None,
        "reason": "equipment_not_set",
        "sessions": 2,
        "last_date": "2026-09-14",
        "status": "resting",
        "weeks_since_last": 3,
        "can_return": False,
    }
    assert (got["OLD"]["weeks_since_last"], got["OLD"]["can_return"]) == (10, True)
    assert [e["template_id"] for e in out["exercises"]] == ["EDGE", "RECENT", "OLD"]  # in use, then the latest rest
    assert out["muscle_groups"]["quadriceps"] == {
        "in_use": ["Squat (Barbell)"], "change_due": [], "can_return": ["Leg Extension (Machine)"]
    }
    assert by_id(rot(store, synced, pause_weeks=3))["RECENT"]["can_return"] is True


def test_a_run_that_reaches_the_window_start_is_open(store, synced):
    weekly(synced, "BENCH", "Bench Press (Barbell)", "chest", "2026-06-22", 16)  # 22 Jun .. 5 Oct
    bench = by_id(rot(store, synced))["BENCH"]
    assert (bench["run_start"], bench["run_weeks"], bench["run_open"], bench["change_due"]) == ("2026-06-22", 16, True, True)
    short = by_id(rot(store, synced, weeks=8))["BENCH"]  # the window starts 13 Aug
    assert (short["run_start"], short["run_weeks"], short["run_open"]) == ("2026-08-17", 8, True)


def test_the_equipment_profile_marks_exercises_and_keeps_them_out_of_can_return(store, synced):
    store.set_gym_equipment(["barbell", "dumbbell"], None)
    weekly(synced, "PRESS", "Leg Press (Machine)", "quadriceps", "2026-07-06", 2)  # resting, can return by time
    weekly(synced, "LUNGE", "Lunge (Dumbbell)", "quadriceps", "2026-07-06", 2)
    weekly(synced, "PULL", "Pull Up", "lats", "2026-09-28", 2)
    weekly(synced, "NAMELESS", None, "lats", "2026-09-28", 2)
    out = rot(store, synced)
    got = by_id(out)
    assert out["equipment_set"] is True
    assert (got["PRESS"]["allowed"], got["PRESS"]["reason"], got["PRESS"]["can_return"]) == (False, "not_available", True)
    assert got["LUNGE"]["allowed"] is True and "reason" not in got["LUNGE"]
    assert (got["PULL"]["equipment"], got["PULL"]["allowed"], got["PULL"]["reason"]) == (None, None, "unknown_equipment")
    assert (got["NAMELESS"]["title"], got["NAMELESS"]["reason"]) == (None, "unknown_equipment")
    assert out["muscle_groups"]["quadriceps"]["can_return"] == ["Lunge (Dumbbell)"]
    assert out["muscle_groups"]["lats"]["in_use"] == ["NAMELESS", "Pull Up"]  # no title: the template id


def test_the_latest_title_wins_and_an_unknown_group_is_named(store, synced):
    synced.lift(d("2026-09-28"), "X", 3, 1000.0, title="Old Name (Cable)")
    synced.lift(d("2026-10-05"), "X", 3, 1000.0, title="New Name (Cable)")
    (x,) = rot(store, synced)["exercises"]
    assert (x["title"], x["muscle_group"], x["equipment"]) == ("New Name (Cable)", "unknown", "cable")


@pytest.mark.anyio
async def test_rotation_over_http_reads_the_stored_history(app):
    async with running_client(app) as client:
        out = payload(await call_tool(client, "get_exercise_rotation", {}))
        assert out["available"] is False and (out["block_weeks"], out["pause_weeks"]) == (6, 4)
        assert (await call_tool(client, "get_exercise_rotation", {"weeks": 4}))["isError"] is True
