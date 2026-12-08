import sqlite3
from datetime import date

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from conftest import TODAY
from coach_mcp import plan
from coach_mcp import store as store_module
from coach_mcp import tools
from coach_mcp.tools import PlannedSession

NOW = "2026-10-01T00:00:00+00:00"


def seed(store, day, status="planned", type_="running", description="Easy run", moved_from_id=None) -> int:
    conn = sqlite3.connect(store.path)
    try:
        cur = conn.execute(
            "INSERT INTO sessions (date, type, description, status, moved_from_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (day, type_, description, status, moved_from_id, NOW, NOW),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def count(store, table) -> int:
    conn = sqlite3.connect(store.path)
    try:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def statuses(store) -> list[tuple[str, str]]:
    conn = sqlite3.connect(store.path)
    try:
        return conn.execute("SELECT date, status FROM sessions ORDER BY id").fetchall()
    finally:
        conn.close()


def planned(day, description="Run", **kw) -> PlannedSession:
    return PlannedSession(date=day, type=kw.pop("type", "running"), description=description, **kw)


def err(fn, *args, **kwargs) -> str:
    with pytest.raises(ToolError) as exc:
        fn(*args, **kwargs)
    return str(exc.value)


# ------------------------------------------------------------------ context


def test_context_has_four_sections_on_empty_store(store):
    ctx = tools.get_coach_context(store, TODAY)
    for key in ("goals", "constraints", "sessions", "notes"):
        assert ctx[key] == []
    assert ctx["today"] == "2026-10-07"
    assert ctx["week"] == {"start": "2026-10-05", "end": "2026-10-11", "iso_week": "2026-W41"}
    assert ctx["to_confirm"] == []
    assert ctx["equipment"] is None


# ---------------------------------------------------------------- equipment


def test_set_equipment_replaces_the_profile_and_the_context_shows_it(store):
    out = tools.set_equipment(store, available=["machine", "barbell", "machine"], details="  Leg press, dumbbells to 40 kg ")
    saved = out["equipment"]
    assert saved["available"] == ["barbell", "machine"]  # catalogue order, once each
    assert saved["details"] == "Leg press, dumbbells to 40 kg" and saved["updated_at"]
    assert tools.get_coach_context(store, TODAY)["equipment"] == saved
    again = tools.set_equipment(store, available=[], details="")["equipment"]
    assert again["available"] == [] and "details" not in again
    assert tools.get_coach_context(store, TODAY)["equipment"]["available"] == []  # an empty profile is still a profile


def test_set_equipment_rejects_an_unknown_key_and_keeps_the_profile(store):
    tools.set_equipment(store, available=["barbell"], details=None)
    assert err(tools.set_equipment, store, available=["barbell", "rings"], details=None) == "unknown equipment: rings"
    assert err(tools.set_equipment, store, available=["barbell"], details="a\x00b")
    assert store.gym_equipment()["available"] == ["barbell"]


def test_check_equipment_sorts_titles_by_what_the_profile_allows(store):
    titles = ["Bench Press (Barbell)", "Leg Press (Machine)", "Pull Up", "Push Up (Bodyweight)"]
    before = tools.check_equipment(store, exercises=titles)
    assert before["equipment"] is None
    assert before["not_available"] == [] and before["to_judge"] == titles[:3]
    assert {e.get("reason") for e in before["exercises"]} == {"equipment_not_set", None}
    tools.set_equipment(store, available=["barbell", "dumbbell"], details="Pull-up bar")
    out = tools.check_equipment(store, exercises=titles)
    assert out["equipment"]["details"] == "Pull-up bar"
    assert [(e["equipment"], e["allowed"]) for e in out["exercises"]] == [
        ("barbell", True), ("machine", False), (None, None), ("bodyweight", True)
    ]
    assert out["not_available"] == ["Leg Press (Machine)"] and out["to_judge"] == ["Pull Up"]
    assert err(tools.check_equipment, store, exercises=["Squat (Barbell)", "   "])


def test_context_lists_active_goals_with_days_remaining(store):
    store.insert_goal({"title": "A", "target_date": "2026-10-17"})
    store.insert_goal({"title": "B"})
    store.insert_goal({"title": "C", "target_date": "2026-10-01"})
    store.insert_goal({"title": "D", "status": "achieved"})
    store.insert_goal({"title": "E", "status": "abandoned"})
    goals = tools.get_coach_context(store, TODAY)["goals"]
    assert [g["title"] for g in goals] == ["C", "A", "B"]
    assert [g.get("days_remaining") for g in goals] == [-6, 10, None]
    assert "days_remaining" not in goals[2]


def test_context_lists_only_active_constraints(store):
    store.insert_constraint({"kind": "injury", "title": "Knee", "details": "left"})
    store.insert_constraint({"kind": "equipment", "title": "No pool", "status": "resolved"})
    constraints = tools.get_coach_context(store, TODAY)["constraints"]
    assert constraints == [{"id": 1, "kind": "injury", "title": "Knee", "status": "active", "details": "left"}]


def test_context_sessions_are_this_iso_week_without_superseded(store):
    seed(store, "2026-10-04")
    mon = seed(store, "2026-10-05")
    seed(store, "2026-10-08", status="superseded")
    sun = seed(store, "2026-10-11")
    seed(store, "2026-10-12")
    sessions = tools.get_coach_context(store, TODAY)["sessions"]
    assert [s["id"] for s in sessions] == [mon, sun]
    assert [s["weekday"] for s in sessions] == ["Mon", "Sun"]


def test_context_returns_latest_ten_notes_newest_first(store):
    ids = []
    for i in range(12):
        day = date(2026, 10, 1 + i // 2)  # two notes share a date
        ids.append(store.insert_note(day, f"note {i}"))
    notes = tools.get_coach_context(store, TODAY)["notes"]
    assert len(notes) == 10
    assert [n["id"] for n in notes] == sorted(ids[2:], reverse=True)
    assert ids[0] not in [n["id"] for n in notes] and ids[1] not in [n["id"] for n in notes]
    dates = [n["date"] for n in notes]
    assert dates == sorted(dates, reverse=True)


# ------------------------------------------------------------- suggestions

EVIDENCE = '{"count":1,"distance_km":9.5,"duration_min":45.0,"source":"garmin","sport":"running"}'


def suggest_row(store, sid, result="matched", final=False, evidence=EVIDENCE, day=TODAY):
    if result == "no_activity":
        evidence = None
    store.upsert_suggestions([(sid, result, final, evidence)], day)


def test_get_plan_shows_the_suggestion_of_planned_sessions(store):
    mon = seed(store, "2026-10-05")
    tue = seed(store, "2026-10-06")
    wed = seed(store, "2026-10-07")
    suggest_row(store, mon)
    suggest_row(store, tue, "no_activity", True)
    before = tools.get_plan(store, TODAY)["adherence"]
    sessions = {s["id"]: s for s in tools.get_plan(store, TODAY)["sessions"]}
    assert sessions[mon]["suggestion"] == {
        "result": "matched",
        "final": False,
        "evidence": {"count": 1, "distance_km": 9.5, "duration_min": 45.0, "source": "garmin", "sport": "running"},
        "evaluated_on": "2026-10-07",
    }
    assert sessions[tue]["suggestion"] == {"result": "no_activity", "final": True, "evaluated_on": "2026-10-07"}
    assert "suggestion" not in sessions[wed]
    assert list(sessions[mon])[-1] == "suggestion"
    assert before == {
        "planned": 3,
        "done": 0,
        "skipped": 0,
        "moved": 0,
        "overdue_planned": 2,
        "completion_rate": None,
    }


@pytest.mark.parametrize("mark", ["done", "skipped", "moved"])
def test_marked_session_keeps_its_status_and_drops_the_suggestion(store, mark):
    sid = seed(store, "2026-10-06")
    suggest_row(store, sid)
    assert "suggestion" in tools.get_plan(store, TODAY)["sessions"][0]
    kwargs = {"new_date": "2026-10-08"} if mark == "moved" else {}
    result = tools.update_session(store, TODAY, session_id=sid, status=mark, **kwargs)
    assert result["session"]["status"] == mark and "suggestion" not in result["session"]
    if mark == "moved":
        assert "suggestion" not in result["moved_copy"]  # the planned copy has no row
    plan = {s["id"]: s for s in tools.get_plan(store, TODAY)["sessions"]}
    assert plan[sid]["status"] == mark and "suggestion" not in plan[sid]
    if mark == "moved":
        assert all("suggestion" not in s for s in plan.values())
    assert sid in store.suggestions_for([sid])  # the row stays in the table
    if mark != "moved":
        back = tools.update_session(store, TODAY, session_id=sid, status="planned")
        assert back["session"]["suggestion"]["result"] == "matched"


def test_context_sessions_carry_the_suggestion_and_to_confirm(store):
    outside = seed(store, "2026-09-29")
    old = seed(store, "2026-09-30")
    tue = seed(store, "2026-10-06")
    tue_done = seed(store, "2026-10-06", status="done")
    today_session = seed(store, "2026-10-07")
    no_row = seed(store, "2026-10-05")
    for sid in (outside, old, tue, tue_done, today_session):
        suggest_row(store, sid)
    ctx = tools.get_coach_context(store, TODAY)
    sessions = {s["id"]: s for s in ctx["sessions"]}
    assert set(sessions) == {no_row, tue, tue_done, today_session}
    assert "suggestion" in sessions[tue] and "suggestion" in sessions[today_session]
    assert "suggestion" not in sessions[no_row] and "suggestion" not in sessions[tue_done]
    assert [s["id"] for s in ctx["to_confirm"]] == [old, tue]
    assert all(s["suggestion"]["result"] == "matched" for s in ctx["to_confirm"])


def test_context_to_confirm_covers_last_week_on_monday(store):
    sat = seed(store, "2026-10-10")
    suggest_row(store, sat, "no_activity", True, day=date(2026, 10, 11))
    ctx = tools.get_coach_context(store, date(2026, 10, 12))
    assert ctx["sessions"] == []
    assert [s["id"] for s in ctx["to_confirm"]] == [sat]


# ---------------------------------------------------------------- save_plan


def seed_week_41(store):
    mon = seed(store, "2026-10-05", status="done")
    tue = seed(store, "2026-10-06", status="planned")
    thu = seed(store, "2026-10-08", status="planned")
    sat = seed(store, "2026-10-10", status="skipped")
    fri = seed(store, "2026-10-09", status="moved")
    copy = seed(store, "2026-10-14", status="planned", moved_from_id=fri)
    return {"mon": mon, "tue": tue, "thu": thu, "sat": sat, "fri": fri, "copy": copy}


def test_save_plan_replaces_planned_keeps_done_and_past(store):
    ids = seed_week_41(store)
    result = tools.save_plan(
        store,
        TODAY,
        week="2026-10-09",
        sessions=[planned("2026-10-08", "New Thu"), planned("2026-10-09", "New Fri")],
    )
    assert result["superseded"] == 1
    assert result["week"] == {"start": "2026-10-05", "end": "2026-10-11", "iso_week": "2026-W41"}
    assert len(result["created_ids"]) == 2
    got = [(s["date"], s["status"], s["description"]) for s in result["sessions"]]
    assert got == [
        ("2026-10-05", "done", "Easy run"),
        ("2026-10-06", "planned", "Easy run"),
        ("2026-10-08", "planned", "New Thu"),
        ("2026-10-09", "moved", "Easy run"),
        ("2026-10-09", "planned", "New Fri"),
        ("2026-10-10", "skipped", "Easy run"),
    ]
    assert dict(statuses(store))["2026-10-14"] == "planned"  # W42 copy untouched
    conn = sqlite3.connect(store.path)
    try:
        assert conn.execute("SELECT status FROM sessions WHERE id = ?", (ids["thu"],)).fetchone()[0] == "superseded"
        assert conn.execute("SELECT status FROM sessions WHERE id = ?", (ids["copy"],)).fetchone()[0] == "planned"
    finally:
        conn.close()


def test_save_plan_with_empty_list_supersedes_future_planned(store):
    past = seed(store, "2026-10-06", status="planned")
    future = seed(store, "2026-10-09", status="planned")
    result = tools.save_plan(store, TODAY, week="2026-10-07", sessions=[])
    assert result["superseded"] == 1 and result["created_ids"] == []
    assert [s["id"] for s in result["sessions"]] == [past]
    assert store.get_session(past)["status"] == "planned"
    assert store.get_session(future)["status"] == "superseded"


def test_save_plan_rejects_date_outside_week_without_writing(store):
    seed(store, "2026-10-09", status="planned")
    before = statuses(store)
    message = err(
        tools.save_plan,
        store,
        TODAY,
        week="2026-10-07",
        sessions=[planned("2026-10-08"), planned("2026-10-13")],
    )
    assert "sessions[1].date" in message and "2026-10-05..2026-10-11" in message
    assert statuses(store) == before


def test_save_plan_rejects_past_session_date(store):
    seed(store, "2026-10-09", status="planned")
    before = statuses(store)
    message = err(tools.save_plan, store, TODAY, week="2026-10-07", sessions=[planned("2026-10-06")])
    assert "in the past" in message
    assert statuses(store) == before


def test_save_plan_accepts_today_as_session_date(store):
    result = tools.save_plan(store, TODAY, week="2026-10-07", sessions=[planned("2026-10-07")])
    assert [s["date"] for s in result["sessions"]] == ["2026-10-07"]


def test_save_plan_rejects_invalid_week_and_dates(store):
    assert "must be YYYY-MM-DD" in err(tools.save_plan, store, TODAY, week="2026-W41", sessions=[])
    assert "is not a valid date" in err(tools.save_plan, store, TODAY, week="2026-02-30", sessions=[])
    message = err(tools.save_plan, store, TODAY, week="2026-10-07", sessions=[planned("7.10.2026")])
    assert "sessions[0].date must be YYYY-MM-DD" in message
    assert count(store, "sessions") == 0


def test_save_plan_rejects_blank_description_and_bad_ids_without_writing(store):
    seed(store, "2026-10-09", status="planned")
    before = statuses(store)
    assert err(tools.save_plan, store, TODAY, week="2026-10-07", sessions=[planned("2026-10-08", "   ")]) == (
        "sessions[0].description must not be empty"
    )
    message = err(
        tools.save_plan,
        store,
        TODAY,
        week="2026-10-07",
        sessions=[planned("2026-10-08", garmin_workout_id="x" * 65)],
    )
    assert "sessions[0].garmin_workout_id" in message
    assert statuses(store) == before


def test_save_plan_stores_optional_fields_and_int_ids(store):
    result = tools.save_plan(
        store,
        TODAY,
        week="2026-10-07",
        sessions=[
            planned(
                "2026-10-08",
                "Tempo",
                intensity="  RPE 7 ",
                duration_min=45,
                distance_km=8.5,
                garmin_workout_id=424242,
                hevy_routine_id="b1c2",
            ),
            planned("2026-10-09", "Plain", type="strength"),
        ],
    )
    full, plain = result["sessions"]
    assert full["garmin_workout_id"] == "424242"
    assert (full["hevy_routine_id"], full["duration_min"], full["distance_km"], full["intensity"]) == (
        "b1c2",
        45,
        8.5,
        "RPE 7",
    )
    assert full["weekday"] == "Thu" and full["type"] == "running"
    for key in ("intensity", "duration_min", "distance_km", "garmin_workout_id", "hevy_routine_id"):
        assert key not in plain


def test_planned_session_shape_is_validated_by_pydantic():
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        PlannedSession(date="2026-10-08", type="yoga", description="x")
    with pytest.raises(pydantic.ValidationError):
        PlannedSession(date="2026-10-08", type="running", description="x", rpe=7)
    with pytest.raises(pydantic.ValidationError):
        PlannedSession(date="2026-10-08", type="running", description="x" * 2001)


# ------------------------------------------------------------------ get_plan


def seed_adherence(store):
    seed(store, "2026-10-01", status="done")
    seed(store, "2026-10-02", status="done")
    seed(store, "2026-10-03", status="skipped")
    seed(store, "2026-10-06", status="planned")  # overdue
    seed(store, "2026-10-09", status="planned")
    moved = seed(store, "2026-10-08", status="moved")
    copy = seed(store, "2026-10-13", status="planned", moved_from_id=moved)
    gone = seed(store, "2026-10-10", status="superseded")
    return moved, copy, gone


def test_get_plan_adherence_counts(store):
    moved, copy, gone = seed_adherence(store)
    result = tools.get_plan(store, TODAY, start_date="2026-10-01", end_date="2026-10-14")
    assert result["adherence"] == {
        "planned": 3,
        "done": 2,
        "skipped": 1,
        "moved": 1,
        "overdue_planned": 1,
        "completion_rate": 0.67,
    }
    by_id = {s["id"]: s for s in result["sessions"]}
    assert gone not in by_id
    assert by_id[moved]["moved_to"] == {"id": copy, "date": "2026-10-13"}
    assert by_id[copy]["moved_from_id"] == moved
    assert "moved_to" not in by_id[copy]


def test_get_plan_include_superseded_lists_but_does_not_count(store):
    moved, copy, gone = seed_adherence(store)
    base = tools.get_plan(store, TODAY, start_date="2026-10-01", end_date="2026-10-14")
    result = tools.get_plan(store, TODAY, start_date="2026-10-01", end_date="2026-10-14", include_superseded=True)
    assert gone in [s["id"] for s in result["sessions"]]
    assert result["adherence"] == base["adherence"]


def test_get_plan_completion_rate_is_null_without_done_or_skipped(store):
    seed(store, "2026-10-08")
    result = tools.get_plan(store, TODAY)
    assert result["adherence"]["completion_rate"] is None
    assert result["adherence"]["planned"] == 1 and result["adherence"]["overdue_planned"] == 0


def test_adherence_overdue_means_planned_before_today(store):
    seed(store, "2026-10-06", status="planned")  # yesterday: overdue
    seed(store, "2026-10-07", status="planned")  # today: still to do
    seed(store, "2026-10-05", status="done")
    rows = store.sessions_between(date(2026, 10, 5), date(2026, 10, 8))
    assert tools.adherence(rows, TODAY) == {
        "planned": 2, "done": 1, "skipped": 0, "moved": 0, "overdue_planned": 1, "completion_rate": 1.0,
    }
    assert tools.adherence(rows, date(2026, 10, 8))["overdue_planned"] == 2
    assert tools.adherence([], TODAY) == {
        "planned": 0, "done": 0, "skipped": 0, "moved": 0, "overdue_planned": 0, "completion_rate": None,
    }


def test_get_plan_defaults_to_this_iso_week(store):
    seed(store, "2026-10-12")
    result = tools.get_plan(store, TODAY)
    assert (result["start"], result["end"]) == ("2026-10-05", "2026-10-11")
    assert result["sessions"] == []
    result = tools.get_plan(store, TODAY, start_date="2026-10-12")
    assert (result["start"], result["end"]) == ("2026-10-12", "2026-10-18")
    assert len(result["sessions"]) == 1


def test_get_plan_rejects_bad_ranges(store):
    assert "is not a valid date" in err(tools.get_plan, store, TODAY, start_date="2026-13-01")
    assert "must be YYYY-MM-DD" in err(tools.get_plan, store, TODAY, start_date="07.10.2026")
    assert "must be YYYY-MM-DD" in err(tools.get_plan, store, TODAY, start_date="２０２６-10-07")
    assert "must be YYYY-MM-DD" in err(tools.get_plan, store, TODAY, start_date="2026-10-07x")
    assert err(tools.get_plan, store, TODAY, start_date="2026-10-08", end_date="2026-10-07") == (
        "start_date must be on or before end_date"
    )
    assert err(tools.get_plan, store, TODAY, start_date="2026-01-01", end_date="2026-04-03") == (
        "date range too long (max 92 days)"
    )
    assert tools.get_plan(store, TODAY, start_date="2026-01-01", end_date="2026-04-02")["sessions"] == []


# ------------------------------------------------------------ update_session


def test_update_session_done_with_note_in_one_call(store):
    sid = seed(store, "2026-10-06")
    result = tools.update_session(store, TODAY, session_id=sid, status="done", note="felt easy")
    assert result["session"]["status"] == "done"
    assert result["note"]["text"] == "felt easy" and result["note"]["date"] == "2026-10-07"
    assert result["note"]["session_id"] == sid
    assert "moved_copy" not in result
    assert store.latest_notes(5)[0]["session_id"] == sid


def test_update_session_rpe_needs_done(store):
    sid = seed(store, "2026-10-06")
    before = store.get_session(sid)
    assert "rpe is only allowed with status 'done'" in err(
        tools.update_session, store, TODAY, session_id=sid, status="skipped", rpe=5
    )
    assert store.get_session(sid) == before


def test_update_session_done_with_rpe_shows_it(store):
    rated, plain = seed(store, "2026-10-05"), seed(store, "2026-10-06")
    result = tools.update_session(store, TODAY, session_id=rated, status="done", rpe=6)
    assert result["session"]["rpe"] == 6
    tools.update_session(store, TODAY, session_id=plain, status="done")
    by_id = {s["id"]: s for s in tools.get_plan(store, TODAY, start_date="2026-10-05", end_date="2026-10-11")["sessions"]}
    assert by_id[rated]["rpe"] == 6 and "rpe" not in by_id[plain]


@pytest.mark.parametrize("rpe", [True, 0, 11, 7.5])
def test_update_session_rpe_out_of_range_direct_call(store, rpe):
    sid = seed(store, "2026-10-06")
    before = store.get_session(sid)
    assert "rpe must be a whole number from 1 to 10" in err(
        tools.update_session, store, TODAY, session_id=sid, status="done", rpe=rpe
    )
    assert store.get_session(sid) == before


def test_update_session_moved_creates_linked_copy(store, monkeypatch):
    sid = tools.save_plan(
        store,
        TODAY,
        week="2026-10-07",
        sessions=[planned("2026-10-08", "Long run", intensity="easy", duration_min=90, distance_km=15, garmin_workout_id=7, hevy_routine_id="r-1")],
    )["created_ids"][0]
    result = tools.update_session(store, TODAY, session_id=sid, status="moved", new_date="2026-10-10", note="knee")
    copy = result["moved_copy"]
    assert result["session"]["status"] == "moved"
    assert result["session"]["moved_to"] == {"id": copy["id"], "date": "2026-10-10"}
    assert copy["date"] == "2026-10-10" and copy["status"] == "planned" and copy["moved_from_id"] == sid
    for key in ("type", "description", "intensity", "duration_min", "distance_km", "garmin_workout_id", "hevy_routine_id"):
        assert copy[key] == result["session"][key]
    assert result["note"]["session_id"] == sid and result["note"]["date"] == "2026-10-07"

    # one transaction: a failing note insert leaves no status change, no copy, no note
    other = seed(store, "2026-10-09")
    sessions_before, notes_before = count(store, "sessions"), count(store, "notes")

    def boom(*_args, **_kwargs):
        raise sqlite3.IntegrityError("boom")

    monkeypatch.setattr(store_module, "_insert_note", boom)
    with pytest.raises(sqlite3.IntegrityError):
        tools.update_session(store, TODAY, session_id=other, status="moved", new_date="2026-10-12", note="x")
    assert store.get_session(other)["status"] == "planned"
    assert (count(store, "sessions"), count(store, "notes")) == (sessions_before, notes_before)


def test_update_session_moved_copy_superseded_by_replan(store):
    tables = ("goals", "athlete_constraints", "sessions", "notes")

    def snapshot():
        conn = sqlite3.connect(store.path)
        try:
            return {t: conn.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in tables}
        finally:
            conn.close()

    plain = seed(store, "2026-10-08")
    plain_copy = tools.update_session(store, TODAY, session_id=plain, status="moved", new_date="2026-10-12")[
        "moved_copy"
    ]["id"]
    before = snapshot()
    message = err(tools.update_session, store, TODAY, session_id=plain, status="done")
    assert message == f"session {plain} was already moved to session {plain_copy} on 2026-10-12; update that one"
    assert snapshot() == before

    sid = seed(store, "2026-10-09")
    copy_id = tools.update_session(store, TODAY, session_id=sid, status="moved", new_date="2026-10-13")["moved_copy"]["id"]
    tools.save_plan(store, TODAY, week="2026-10-13", sessions=[planned("2026-10-14", "Other")])
    assert store.get_session(copy_id)["status"] == "superseded"
    before = snapshot()
    message = err(tools.update_session, store, TODAY, session_id=sid, status="done")
    assert "which a later plan superseded" in message and f"session {copy_id}" in message
    assert message == (
        f"session {sid} was moved to session {copy_id} on 2026-10-13, which a later plan superseded; nothing left to update"
    )
    assert snapshot() == before


def test_update_session_move_rules(store):
    planned_id = seed(store, "2026-10-08")
    done_id = seed(store, "2026-10-06", status="done")
    moved_id = seed(store, "2026-10-09", status="moved")
    copy_id = seed(store, "2026-10-12", moved_from_id=moved_id)
    gone_id = seed(store, "2026-10-09", status="superseded")
    before = statuses(store)
    notes_before = count(store, "notes")

    def upd(**kw):
        return err(tools.update_session, store, TODAY, **kw)

    assert upd(session_id=planned_id, status="moved") == "new_date is required for status 'moved'"
    assert upd(session_id=planned_id, status="moved", new_date="2026-10-08") == (
        "new_date must differ from the session date"
    )
    assert upd(session_id=planned_id, status="moved", new_date="2026-10-06") == "new_date must be today or later"
    assert upd(session_id=planned_id, status="done", new_date="2026-10-10") == (
        "new_date is only allowed with status 'moved'"
    )
    assert upd(session_id=done_id, status="moved", new_date="2026-10-10") == "only a planned session can be moved"
    assert upd(session_id=moved_id, status="done") == (
        f"session {moved_id} was already moved to session {copy_id} on 2026-10-12; update that one"
    )
    assert upd(session_id=gone_id, status="done") == (
        f"session {gone_id} was superseded by a later plan and cannot be updated"
    )
    assert upd(session_id=planned_id, status="done", note="   ") == "note must not be empty"
    assert "is not a valid date" in upd(session_id=planned_id, status="moved", new_date="2026-02-30")
    assert statuses(store) == before and count(store, "notes") == notes_before


def test_update_session_move_to_today_is_allowed(store):
    sid = seed(store, "2026-10-06")
    result = tools.update_session(store, TODAY, session_id=sid, status="moved", new_date="2026-10-07")
    assert result["moved_copy"]["date"] == "2026-10-07"


def test_update_session_unknown_id(store):
    assert err(tools.update_session, store, TODAY, session_id=999, status="done") == "session 999 not found"


def test_update_session_refuses_done_after_today(store):
    tomorrow = seed(store, "2026-10-08")
    before = (statuses(store), count(store, "notes"))
    assert err(tools.update_session, store, TODAY, session_id=tomorrow, status="done", note="ran early") == (
        f"session {tomorrow} is planned for 2026-10-08, after today, and cannot be marked done yet"
    )
    assert (statuses(store), count(store, "notes")) == before
    assert tools.update_session(store, TODAY, session_id=tomorrow, status="skipped")["session"]["status"] == "skipped"
    today_id = seed(store, "2026-10-07")
    assert tools.update_session(store, TODAY, session_id=today_id, status="done")["session"]["status"] == "done"


REFUSAL_ERRORS = [
    (plan.Refusal(plan.Reason.NOT_FOUND, 5), "session 5 not found"),
    (plan.Refusal(plan.Reason.SUPERSEDED, 5), "session 5 was superseded by a later plan and cannot be updated"),
    (plan.Refusal(plan.Reason.MOVED, 5), "session 5 was already moved; update that one"),
    (
        plan.Refusal(plan.Reason.MOVED_TO, 5, copy_id=6, copy_day=date(2026, 10, 9)),
        "session 5 was already moved to session 6 on 2026-10-09; update that one",
    ),
    (
        plan.Refusal(plan.Reason.COPY_SUPERSEDED, 5, copy_id=6, copy_day=date(2026, 10, 9)),
        "session 5 was moved to session 6 on 2026-10-09, which a later plan superseded; nothing left to update",
    ),
    (
        plan.Refusal(plan.Reason.FUTURE, 5, day=date(2026, 10, 8)),
        "session 5 is planned for 2026-10-08, after today, and cannot be marked done yet",
    ),
    (plan.Refusal(plan.Reason.NOT_PLANNED, 5), "only a planned session can be moved"),
    (plan.Refusal(plan.Reason.SAME_DATE, 5), "new_date must differ from the session date"),
    (plan.Refusal(plan.Reason.PAST_DATE, 5), "new_date must be today or later"),
    (plan.Refusal(plan.Reason.ALREADY_MARKED, 5, status="done"), "session 5 is already done; nothing changed"),
    (plan.Refusal(plan.Reason.TEXT_EMPTY), "note must not be empty"),
    (plan.Refusal(plan.Reason.TEXT_NUL), "note must not contain NUL characters"),
    (plan.Refusal(plan.Reason.TEXT_TOO_LONG, length=2001), "note must be at most 2000 characters"),
]


def test_every_refusal_reason_has_a_tool_error():
    assert {refusal.reason for refusal, _text in REFUSAL_ERRORS} == set(plan.Reason)
    for refusal, text in REFUSAL_ERRORS:
        assert str(tools.refusal_error(refusal, "note")) == text
    assert str(tools.refusal_error(plan.Refusal(plan.Reason.TEXT_EMPTY), "text")) == "text must not be empty"


def test_add_note_names_a_bad_text_before_a_bad_date(store):
    assert err(tools.add_note, store, TODAY, text="  ", date="yesterday") == "text must not be empty"
    assert err(tools.add_note, store, TODAY, text="x" * 2001) == "text must be at most 2000 characters"
    assert count(store, "notes") == 0


def test_update_session_back_to_planned_and_same_status(store):
    sid = seed(store, "2026-10-06", status="done")
    assert tools.update_session(store, TODAY, session_id=sid, status="planned")["session"]["status"] == "planned"
    before = (count(store, "sessions"), count(store, "notes"))
    result = tools.update_session(store, TODAY, session_id=sid, status="planned")
    assert result["session"]["status"] == "planned" and "note" not in result and "moved_copy" not in result
    assert (count(store, "sessions"), count(store, "notes")) == before
    result = tools.update_session(store, TODAY, session_id=sid, status="planned", note="again")
    assert result["note"]["text"] == "again" and count(store, "notes") == before[1] + 1


# ------------------------------------------------- goals, constraints, notes


def test_set_goal_create_update_and_clear(store):
    created = tools.set_goal(store, TODAY, title="Half marathon", target_date="2026-10-17", target="sub 1:45")
    goal = created["goal"]
    assert created["created"] is True and goal["status"] == "active" and goal["days_remaining"] == 10
    gid = goal["id"]

    achieved = tools.set_goal(store, TODAY, goal_id=gid, status="achieved")
    assert achieved["created"] is False
    assert achieved["goal"]["status"] == "achieved"
    assert achieved["goal"]["title"] == "Half marathon" and achieved["goal"]["target_date"] == "2026-10-17"

    cleared = tools.set_goal(store, TODAY, goal_id=gid, target_date="")["goal"]
    assert "target_date" not in cleared and "days_remaining" not in cleared and cleared["target"] == "sub 1:45"

    renamed = tools.set_goal(store, TODAY, goal_id=gid, title="New")["goal"]
    assert renamed["title"] == "New" and renamed["status"] == "achieved" and renamed["target"] == "sub 1:45"


def test_set_goal_errors(store):
    gid = tools.set_goal(store, TODAY, title="Keep", target_date="2026-12-01")["goal"]["id"]
    before = store.list_goals()
    assert err(tools.set_goal, store, TODAY) == "title is required to create a goal"
    assert err(tools.set_goal, store, TODAY, title="   ") == "title must not be empty"
    assert err(tools.set_goal, store, TODAY, goal_id=gid, title="") == "title must not be empty"
    assert err(tools.set_goal, store, TODAY, goal_id=999, title="x") == "goal 999 not found"
    assert err(tools.set_goal, store, TODAY, goal_id=gid) == "nothing to update"
    assert "must be YYYY-MM-DD" in err(tools.set_goal, store, TODAY, title="x", target_date="soon")
    assert "is not a valid date" in err(tools.set_goal, store, TODAY, goal_id=gid, target_date="2026-02-30")
    assert store.list_goals() == before


def test_set_goal_create_treats_blank_optionals_as_absent(store):
    goal = tools.set_goal(store, TODAY, title=" Run ", target="  ", target_date="", target_result="")["goal"]
    assert goal == {"id": goal["id"], "title": "Run", "status": "active"}


def test_set_constraint_create_resolve_and_errors(store):
    created = tools.set_constraint(store, TODAY, kind="injury", title="Knee", details="left, no downhill")
    assert created["created"] is True
    assert created["constraint"] == {
        "id": created["constraint"]["id"],
        "kind": "injury",
        "title": "Knee",
        "status": "active",
        "details": "left, no downhill",
    }
    cid = created["constraint"]["id"]
    assert tools.set_constraint(store, TODAY, constraint_id=cid, status="resolved")["constraint"]["status"] == "resolved"
    assert tools.get_coach_context(store, TODAY)["constraints"] == []

    assert err(tools.set_constraint, store, TODAY, title="No kind") == (
        "kind and title are required to create a constraint"
    )
    assert err(tools.set_constraint, store, TODAY, kind="injury") == (
        "kind and title are required to create a constraint"
    )
    assert err(tools.set_constraint, store, TODAY, constraint_id=cid, title="  ") == "title must not be empty"
    assert err(tools.set_constraint, store, TODAY, constraint_id=999, status="resolved") == "constraint 999 not found"
    assert err(tools.set_constraint, store, TODAY, constraint_id=cid) == "nothing to update"
    cleared = tools.set_constraint(store, TODAY, constraint_id=cid, details="")["constraint"]
    assert "details" not in cleared and cleared["title"] == "Knee"
    assert tools.set_constraint(store, TODAY, constraint_id=cid, status="active", kind="limitation")["constraint"][
        "kind"
    ] == "limitation"


def test_add_note_defaults_to_today_and_links_session(store):
    sid = seed(store, "2026-10-08")
    assert tools.add_note(store, TODAY, text="  hello ")["note"] == {"id": 1, "date": "2026-10-07", "text": "hello"}
    explicit = tools.add_note(store, TODAY, text="old", date="2026-09-01")["note"]
    assert explicit["date"] == "2026-09-01"
    linked = tools.add_note(store, TODAY, text="felt heavy", session_id=sid)["note"]
    assert linked["session_id"] == sid
    count_before = count(store, "notes")
    assert err(tools.add_note, store, TODAY, text="x", session_id=999) == "session 999 not found"
    assert "must be YYYY-MM-DD" in err(tools.add_note, store, TODAY, text="x", date="yesterday")
    assert err(tools.add_note, store, TODAY, text="  ") == "text must not be empty"
    assert count(store, "notes") == count_before


# -------------------------------------------------------- search and lists


def found(store, **kwargs) -> list[int]:
    return [n["id"] for n in tools.search_notes(store, TODAY, **kwargs)["notes"]]


def test_search_notes_newest_first_with_limit_and_more(store):
    # The oldest note repeats the word, so bm25 rank order differs from date order.
    oldest = store.insert_note(date(2026, 9, 1), "koleno koleno koleno")
    store.insert_note(date(2026, 9, 20), "Easy run, nothing special")
    a = store.insert_note(date(2026, 10, 1), "Bolí koleno")
    b = store.insert_note(date(2026, 10, 1), "Koleno po běhu")
    c = store.insert_note(date(2026, 10, 3), "Koleno už nebolí")
    newest = store.insert_note(date(2026, 10, 5), "Koleno ok")
    store.insert_note(date(2026, 10, 6), "Dobrý spánek")
    newest_first = [newest, c, b, a, oldest]
    top3 = tools.search_notes(store, TODAY, query="koleno", limit=3)
    assert [n["id"] for n in top3["notes"]] == newest_first[:3] and top3["more"] is True
    top5 = tools.search_notes(store, TODAY, query="koleno", limit=5)
    assert [n["id"] for n in top5["notes"]] == newest_first and top5["more"] is False
    assert tools.search_notes(store, TODAY, query="koleno", limit=4)["more"] is True
    default = tools.search_notes(store, TODAY, query="spanek")
    assert len(default["notes"]) == 1 and default["more"] is False
    assert tools.search_notes(store, TODAY, query="zzz") == {"notes": [], "more": False}
    assert top3["notes"][0] == {"id": newest, "date": "2026-10-05", "text": "Koleno ok"}


def test_search_notes_filters_by_date_range_and_session(store):
    sid = seed(store, "2026-10-08")
    n1 = store.insert_note(date(2026, 9, 30), "koleno před rozsahem")
    n2 = store.insert_note(date(2026, 10, 1), "koleno na začátku")
    n3 = store.insert_note(date(2026, 10, 3), "koleno v tréninku", sid)
    n4 = store.insert_note(date(2026, 10, 5), "koleno na konci")
    n5 = store.insert_note(date(2026, 10, 6), "koleno po rozsahu")
    n6 = store.insert_note(date(2026, 10, 2), "koleno v tréninku podruhé", sid)
    n7 = store.insert_note(date(2026, 10, 4), "kotník v tréninku", sid)
    assert n7 > n6
    assert found(store, query="koleno") == [n5, n4, n3, n6, n2, n1]
    assert found(store, query="koleno", start_date="2026-10-01") == [n5, n4, n3, n6, n2]
    assert found(store, query="koleno", end_date="2026-10-05") == [n4, n3, n6, n2, n1]
    assert found(store, query="koleno", start_date="2026-10-01", end_date="2026-10-05") == [n4, n3, n6, n2]
    assert found(store, query="koleno", start_date="2026-10-03", end_date="2026-10-03") == [n3]
    assert found(store, query="koleno", session_id=sid) == [n3, n6]
    assert found(store, query="koleno", session_id=sid, start_date="2026-10-03") == [n3]
    assert found(store, query="koleno", session_id=sid, end_date="2026-10-02") == [n6]


def test_search_notes_rejects_bad_input(store):
    store.insert_note(date(2026, 10, 1), "koleno")
    assert err(tools.search_notes, store, TODAY, query="  ") == "query must not be empty"
    assert err(tools.search_notes, store, TODAY, query="a\x00") == "query must not contain NUL characters"
    assert (
        err(tools.search_notes, store, TODAY, query="koleno", start_date="2026-10-05", end_date="2026-10-01")
        == "start_date must be on or before end_date"
    )
    assert "must be YYYY-MM-DD" in err(tools.search_notes, store, TODAY, query="koleno", start_date="yesterday")
    assert "must be YYYY-MM-DD" in err(tools.search_notes, store, TODAY, query="koleno", end_date="tomorrow")
    assert err(tools.search_notes, store, TODAY, query="koleno", session_id=999) == "session 999 not found"


@pytest.mark.parametrize(
    "query",
    ['"unterminated', "knee AND", "(", "low-carb", "foo:bar", "*", "koleno,", "jak se cítím?"],
)
def test_search_notes_malformed_query_is_a_tool_error(store, query):
    store.insert_note(date(2026, 10, 1), "Bolí koleno")
    message = err(tools.search_notes, store, TODAY, query=query)
    assert message == tools.SEARCH_QUERY_ERROR
    assert "fts5" not in message and "no such column" not in message and "syntax error" not in message


def test_search_notes_query_error_hides_the_sqlite_error(store):
    """The SQLite message echoes the query; `from None` keeps it out of the exception chain shown by tracebacks."""
    store.insert_note(date(2026, 10, 1), "Bolí koleno")
    with pytest.raises(ToolError) as exc:
        tools.search_notes(store, TODAY, query="PRIVATE-QUERY-TEXT")
    assert exc.value.__cause__ is None and exc.value.__suppress_context__ is True
    assert str(exc.value) == tools.SEARCH_QUERY_ERROR


def test_search_notes_locked_database_is_not_a_query_error(store, monkeypatch):
    store.insert_note(date(2026, 10, 1), "Bolí koleno")

    def connect_without_wait() -> sqlite3.Connection:
        conn = sqlite3.connect(store.path, timeout=0)
        conn.row_factory = sqlite3.Row
        return conn

    locker = sqlite3.connect(store.path, isolation_level=None)
    try:
        locker.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(store, "_connect", connect_without_wait)
        with pytest.raises(sqlite3.OperationalError) as exc:
            tools.search_notes(store, TODAY, query="koleno")
        assert exc.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_search_notes_operators(store):
    first = store.insert_note(date(2026, 10, 1), "Bolí koleno, low-carb dieta")
    second = store.insert_note(date(2026, 10, 2), "Běh v pohodě")
    assert found(store, query="koleno OR beh") == [second, first]
    assert found(store, query="koleno NOT beh") == [first]
    assert found(store, query="koleno beh") == []
    assert found(store, query='"low-carb"') == [first]
    assert found(store, query="bol*") == [first]
    assert found(store, query='"bolí koleno"') == [first]
    assert found(store, query='"koleno boli"') == []
    assert found(store, query="bolest") == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("koleno", {1}),
        ("KOLENO", {1}),
        ("bolí", {1}),
        ("boli", {1}),
        ("běhu", {1, 2}),
        ("behu", {1, 2}),
        ('"prave koleno"', {1}),
        ("únava", {2}),
        ("unava", {2}),
        ("Únava", {2}),
    ],
)
def test_search_ignores_diacritics_and_case(store, query, expected):
    assert store.insert_note(date(2026, 10, 1), "Bolí mě pravé koleno po běhu") == 1
    assert store.insert_note(date(2026, 10, 2), "Unava po behu bez diakritiky") == 2
    assert set(found(store, query=query)) == expected


def test_new_note_is_found_at_once(store):
    sid = seed(store, "2026-10-06")
    added = tools.add_note(store, TODAY, text="Kotník oteklý")["note"]
    assert tools.search_notes(store, TODAY, query="kotnik")["notes"] == [added]
    result = tools.update_session(store, TODAY, session_id=sid, status="done", note="Lýtko tuhé")
    hit = tools.search_notes(store, TODAY, query="lytko")["notes"]
    assert hit == [result["note"]] and hit[0]["session_id"] == sid


def test_list_goals_returns_every_status(store):
    assert tools.list_goals(store, TODAY) == {"goals": []}
    active = tools.set_goal(store, TODAY, title="Half marathon", target_date="2026-10-17")["goal"]["id"]
    achieved = tools.set_goal(store, TODAY, title="First 10k", target_date="2026-09-01")["goal"]["id"]
    abandoned = tools.set_goal(store, TODAY, title="Sub 20 5k")["goal"]["id"]
    later = tools.set_goal(store, TODAY, title="Marathon", target_date="2026-12-01")["goal"]["id"]
    tools.set_goal(store, TODAY, goal_id=achieved, status="achieved")
    tools.set_goal(store, TODAY, goal_id=abandoned, status="abandoned")
    goals = tools.list_goals(store, TODAY)["goals"]
    assert [(g["id"], g["title"], g["status"]) for g in goals] == [
        (achieved, "First 10k", "achieved"),
        (active, "Half marathon", "active"),
        (later, "Marathon", "active"),
        (abandoned, "Sub 20 5k", "abandoned"),
    ]
    assert all(g["created_at"] and g["updated_at"] and g["updated_at"] >= g["created_at"] for g in goals)
    assert goals[0]["days_remaining"] == -36 and goals[1]["days_remaining"] == 10
    assert "days_remaining" not in goals[3] and "target_date" not in goals[3]
    context = tools.get_coach_context(store, TODAY)["goals"]
    assert [g["title"] for g in context] == ["Half marathon", "Marathon"]


def test_list_constraints_returns_active_and_resolved(store):
    assert tools.list_constraints(store, TODAY) == {"constraints": []}
    active = tools.set_constraint(store, TODAY, kind="limitation", title="Travel", details="no gym")["constraint"]["id"]
    resolved = tools.set_constraint(store, TODAY, kind="injury", title="Knee")["constraint"]["id"]
    tools.set_constraint(store, TODAY, constraint_id=resolved, status="resolved")
    items = tools.list_constraints(store, TODAY)["constraints"]
    assert [(c["id"], c["title"], c["status"]) for c in items] == [
        (active, "Travel", "active"),
        (resolved, "Knee", "resolved"),
    ]
    assert items[0]["kind"] == "limitation" and items[0]["details"] == "no gym" and items[1]["kind"] == "injury"
    assert all(c["created_at"] and c["updated_at"] for c in items)
    assert items[1]["updated_at"] >= items[1]["created_at"]
    assert [c["title"] for c in tools.get_coach_context(store, TODAY)["constraints"]] == ["Travel"]


# ------------------------------------------------------------- no hard delete


NUL_CASES = {
    "goal title": lambda st: tools.set_goal(st, TODAY, title="\x00abc"),
    "goal target": lambda st: tools.set_goal(st, TODAY, title="Goal", target="a\x00"),
    "constraint details": lambda st: tools.set_constraint(st, TODAY, kind="injury", title="Knee", details="x\x00y"),
    "plan description": lambda st: tools.save_plan(st, TODAY, week="2026-10-07", sessions=[planned("2026-10-08", "\x00run")]),
    "plan intensity": lambda st: tools.save_plan(
        st, TODAY, week="2026-10-07", sessions=[planned("2026-10-08", intensity="easy\x00")]
    ),
    "plan hevy_routine_id": lambda st: tools.save_plan(
        st, TODAY, week="2026-10-07", sessions=[planned("2026-10-08", hevy_routine_id="r\x00")]
    ),
    "note text": lambda st: tools.add_note(st, TODAY, text="\x00"),
    "update note": lambda st: tools.update_session(st, TODAY, session_id=1, status="done", note="ok\x00"),
}
NUL_FIELDS = {
    "goal title": "title",
    "goal target": "target",
    "constraint details": "details",
    "plan description": "sessions[0].description",
    "plan intensity": "sessions[0].intensity",
    "plan hevy_routine_id": "sessions[0].hevy_routine_id",
    "note text": "text",
    "update note": "note",
}


@pytest.mark.parametrize("case", list(NUL_CASES))
def test_nul_characters_are_rejected_without_writing(store, case):
    seed(store, "2026-10-08")
    tables = ("goals", "athlete_constraints", "sessions", "notes")
    before = {t: count(store, t) for t in tables}
    assert err(NUL_CASES[case], store) == f"{NUL_FIELDS[case]} must not contain NUL characters"
    assert {t: count(store, t) for t in tables} == before
    assert statuses(store) == [("2026-10-08", "planned")]


def test_writes_never_reduce_row_counts(store):
    tables = ("goals", "athlete_constraints", "sessions", "notes")

    def snapshot():
        return {t: count(store, t) for t in tables}

    def step(fn, *args, **kwargs):
        before = snapshot()
        fn(store, TODAY, *args, **kwargs)
        after = snapshot()
        assert all(after[t] >= before[t] for t in tables), (fn.__name__, before, after)

    step(tools.set_goal, title="G1")
    step(tools.set_goal, title="G2", target_date="2027-01-01")
    step(tools.set_goal, goal_id=1, status="abandoned")
    step(tools.set_constraint, kind="injury", title="Knee")
    step(tools.set_constraint, constraint_id=1, status="resolved")
    plan = [planned("2026-10-08"), planned("2026-10-09")]
    step(tools.save_plan, week="2026-10-07", sessions=plan)
    step(tools.save_plan, week="2026-10-07", sessions=plan[:1])
    step(tools.save_plan, week="2026-10-07", sessions=[])
    sid = store.sessions_between(date(2026, 10, 5), date(2026, 10, 11), include_superseded=True)[-1]["id"]
    seed_id = seed(store, "2026-10-09")
    step(tools.update_session, session_id=seed_id, status="moved", new_date="2026-10-10", note="n")
    step(tools.update_session, session_id=seed_id + 1, status="skipped")
    step(tools.add_note, text="n2", session_id=sid)
    assert snapshot()["sessions"] >= 5


# ------------------------------------------------- goal metric and target_value (PR 14)


def make_goal(store, **kw) -> dict:
    return tools.set_goal(store, TODAY, title=kw.pop("title", "Goal"), **kw)["goal"]


def stored(store, gid) -> tuple:
    row = store.get_goal(gid)
    return row["metric"], row["target_value"]


def test_set_goal_race_metric_stores_seconds_and_shows_time(store):
    goal = make_goal(store, metric="race_half_marathon", target_value="1:36:40")
    assert goal["metric"] == "race_half_marathon" and goal["target_value"] == "1:36:40"
    assert stored(store, goal["id"]) == ("race_half_marathon", 5800.0)


def test_set_goal_vo2max_accepts_number_and_text(store):
    first = make_goal(store, metric="vo2max_running", target_value=55.0)
    second = make_goal(store, metric="vo2max_running", target_value="55.5")
    assert (first["target_value"], second["target_value"]) == (55.0, 55.5)
    assert stored(store, first["id"]) == ("vo2max_running", 55.0)
    assert stored(store, second["id"]) == ("vo2max_running", 55.5)


def test_set_goal_metric_without_target_and_context(store):
    goal = make_goal(store, metric="race_5k")
    assert goal["metric"] == "race_5k" and "target_value" not in goal
    shown = tools.get_coach_context(store, TODAY)["goals"][0]
    assert shown["metric"] == "race_5k"
    plain = make_goal(store, title="Plain")
    assert "metric" not in plain and "target_value" not in plain  # goals without a metric keep their output


def test_set_goal_target_without_metric(store):
    assert err(tools.set_goal, store, TODAY, title="x", target_value="1:00:00") == "target_value needs a metric"
    assert err(tools.set_goal, store, TODAY, title="x", metric="", target_value=55.0) == "target_value needs a metric"
    goal = make_goal(store, metric="", target_value="")  # empty strings count as absent
    assert "metric" not in goal


@pytest.mark.parametrize("text", ["1:36:40", "21:30", " 0:21:30 ", "59:59"])
def test_set_goal_accepts_time_formats(store, text):
    make_goal(store, metric="race_10k", target_value=text)


@pytest.mark.parametrize("value", ["1:5:00", "1:60:00", "21:3", "abc", "100:00:00", "1:2:3:4", "1.5", 95.0, True])
def test_set_goal_rejects_bad_race_formats(store, value):
    message = "target_value for race_marathon must be a time H:MM:SS or MM:SS, e.g. 1:45:00"
    assert err(tools.set_goal, store, TODAY, title="x", metric="race_marathon", target_value=value) == message


@pytest.mark.parametrize(
    ("metric", "ok", "bad"),
    [
        ("race_5k", ["10:00", "2:00:00"], ["9:59", "2:00:01"]),
        ("race_10k", ["20:00", "4:00:00"], ["19:59", "4:00:01"]),
        ("race_half_marathon", ["45:00", "8:00:00"], ["44:59", "8:00:01"]),
        ("race_marathon", ["1:45:00", "12:00:00"], ["1:44:59", "12:00:01"]),
        ("vo2max_running", [20, 95, 20.0, 95.0], [19.9, 95.1, 0.0, 1000.0]),
    ],
)
def test_set_goal_bounds_per_metric(store, metric, ok, bad):
    for value in ok:
        make_goal(store, metric=metric, target_value=value)
    for value in bad:
        message = err(tools.set_goal, store, TODAY, title="x", metric=metric, target_value=value)
        assert message.startswith(f"target_value for {metric} must be between ")


def test_set_goal_bounds_message_and_minutes_seconds_form(store):
    message = err(tools.set_goal, store, TODAY, title="x", metric="race_half_marathon", target_value="1:45")
    assert message == "target_value for race_half_marathon must be between 45:00 and 8:00:00"  # 1 min 45 s
    assert err(tools.set_goal, store, TODAY, title="x", metric="vo2max_running", target_value=19.9) == (
        "target_value for vo2max_running must be between 20 and 95"
    )


@pytest.mark.parametrize("value", ["1e3", "nan", "55.", "-5", "x", [], True, float("inf"), float("nan"), "1:00"])
def test_set_goal_vo2max_rejects_bad_values(store, value):
    message = err(tools.set_goal, store, TODAY, title="x", metric="vo2max_running", target_value=value)
    assert message == "target_value for vo2max_running must be a number, e.g. 55"


def test_set_goal_vo2max_rounds_to_one_decimal(store):
    goal = make_goal(store, metric="vo2max_running", target_value="55.25")
    assert stored(store, goal["id"])[1] == round(55.25, 1)
    assert make_goal(store, metric="vo2max_running", target_value=" 52 ")["target_value"] == 52.0


def test_set_goal_update_target_uses_the_stored_metric(store):
    gid = make_goal(store, metric="race_10k", target_value="45:00")["id"]
    changed = tools.set_goal(store, TODAY, goal_id=gid, target_value="44:00")["goal"]
    assert changed["target_value"] == "44:00" and stored(store, gid) == ("race_10k", 2640.0)
    assert "must be between 20:00 and 4:00:00" in err(tools.set_goal, store, TODAY, goal_id=gid, target_value="19:59")
    plain = make_goal(store, title="Plain")["id"]
    assert err(tools.set_goal, store, TODAY, goal_id=plain, target_value="45:00") == "target_value needs a metric"


def test_set_goal_changing_the_metric_needs_a_new_target(store):
    gid = make_goal(store, metric="race_10k", target_value="45:00")["id"]
    message = "changing the metric needs a new target_value (or an empty string to clear it)"
    assert err(tools.set_goal, store, TODAY, goal_id=gid, metric="race_5k") == message
    assert stored(store, gid) == ("race_10k", 2700.0)
    same = tools.set_goal(store, TODAY, goal_id=gid, metric="race_10k")["goal"]  # re-given: the target stays
    assert same["target_value"] == "45:00"
    both = tools.set_goal(store, TODAY, goal_id=gid, metric="race_5k", target_value="21:00")["goal"]
    assert (both["metric"], both["target_value"]) == ("race_5k", "21:00")
    cleared = tools.set_goal(store, TODAY, goal_id=gid, metric="race_10k", target_value="")["goal"]
    assert cleared["metric"] == "race_10k" and "target_value" not in cleared
    assert tools.set_goal(store, TODAY, goal_id=gid, metric="race_marathon")["goal"]["metric"] == "race_marathon"


def test_set_goal_empty_metric_clears_both(store):
    gid = make_goal(store, metric="race_10k", target_value="45:00")["id"]
    message = "an empty metric clears target_value; do not give both"
    assert err(tools.set_goal, store, TODAY, goal_id=gid, metric="", target_value="1:00:00") == message
    assert stored(store, gid) == ("race_10k", 2700.0)
    cleared = tools.set_goal(store, TODAY, goal_id=gid, metric="")["goal"]
    assert "metric" not in cleared and stored(store, gid) == (None, None)
    gid2 = make_goal(store, metric="race_10k", target_value="45:00")["id"]
    only_target = tools.set_goal(store, TODAY, goal_id=gid2, target_value="")["goal"]
    assert only_target["metric"] == "race_10k" and "target_value" not in only_target
    assert tools.set_goal(store, TODAY, goal_id=gid2, metric="", target_value="")["goal"].get("metric") is None


def test_set_goal_update_with_only_metric_or_target_is_an_update(store):
    gid = make_goal(store)["id"]
    assert tools.set_goal(store, TODAY, goal_id=gid, metric="race_5k")["created"] is False
    assert tools.set_goal(store, TODAY, goal_id=gid, target_value="21:00")["goal"]["target_value"] == "21:00"
    assert err(tools.set_goal, store, TODAY, goal_id=gid) == "nothing to update"


def test_set_goal_unknown_id_with_only_a_metric(store):
    assert err(tools.set_goal, store, TODAY, goal_id=999, metric="race_5k") == "goal 999 not found"
    assert err(tools.set_goal, store, TODAY, goal_id=999, target_value="1:00:00") == "goal 999 not found"
    assert err(tools.set_goal, store, TODAY, goal_id=999) == "nothing to update"


def test_list_goals_shows_metric_and_target(store):
    make_goal(store, metric="race_5k", target_value="21:30")
    (goal,) = tools.list_goals(store, TODAY)["goals"]
    assert (goal["metric"], goal["target_value"]) == ("race_5k", "21:30")
