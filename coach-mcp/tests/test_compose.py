"""``compose_briefing`` reads Garmin, the plan and the suggestions; the entry point knows only its own commands."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest
from fakes import FakeGarmin

from coach_mcp.__main__ import main
from coach_mcp.compose import compose_briefing
from coach_mcp.store import Store
from garmin_payloads import GREEN_SNAPSHOT, device_status, garmin_data

D = date(2026, 10, 7)


@pytest.mark.anyio
async def test_compose_briefing_reads_garmin_and_the_plan(db_path):
    store = Store(db_path)
    store.replace_planned(D, D, D, [{"date": D, "type": "running", "description": "Easy", "duration_min": 40}])
    garmin = FakeGarmin(garmin_data(snapshot={**GREEN_SNAPSHOT, "resting_hr": {"today": 60, "avg_7d": 50}}))
    briefing = await compose_briefing(store, garmin, D)
    assert garmin.days == [D]
    assert [p["description"] for p in briefing.payload["planned"]] == ["Easy"]
    rhr = next(a for a in briefing.payload["alerts"] if a["key"] == "resting_hr_elevated")
    assert rhr == {"key": "resting_hr_elevated", "holds": True}
    assert briefing.payload["text"] == briefing.text and briefing.title.endswith("morning briefing 7 Oct")


@pytest.mark.anyio
async def test_compose_briefing_labels_a_check_older_than_the_last_sync(db_path):
    store = Store(db_path)
    day_before = D - timedelta(days=1)
    ids = store.replace_planned(
        day_before, day_before, day_before, [{"date": day_before, "type": "running", "description": "Intervaly"}]
    )[1]
    store.upsert_suggestions([(ids[0], "no_activity", False, None)], D)
    garmin = FakeGarmin(garmin_data(device=device_status("2026-10-07T04:58:12Z", "2026-10-07T06:58")))
    stale = "při noční kontrole, před poslední synchronizací hodinek (nemusí platit): běh – Intervaly."

    def set_checked(value: str) -> None:
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("UPDATE session_suggestions SET updated_at = ? WHERE session_id = ?", (value, ids[0]))
            conn.commit()
        finally:
            conn.close()

    set_checked("2026-10-07T01:30:00+00:00")
    assert stale in (await compose_briefing(store, garmin, D, "cs")).body
    set_checked("2026-10-07T05:30:00+00:00")  # after the 04:58:12Z sync
    body = (await compose_briefing(store, garmin, D, "cs")).body
    assert stale not in body and "Včera v plánu bez aktivity v Garminu: běh – Intervaly." in body
    assert garmin.calls == 2  # every call reads Garmin again


def test_main_knows_no_send_commands(capsys):
    usage = "usage: python -m coach_mcp [backup | restore [PATH]]\n"
    for args in (["bogus"], ["send-briefing"], ["send-weekly-report"]):
        assert main(args) == 2
        assert capsys.readouterr().err == usage
