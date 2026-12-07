"""``compose_briefing``: the one place that reads Garmin and the coach plan and builds the daily briefing."""

from __future__ import annotations

from datetime import date, timedelta

from . import tools
from .briefing import Briefing, build_briefing
from .garmin import GarminSource
from .history_view import HistoryView
from .load import load_signals
from .messages import DEFAULT_LANGUAGE
from .store import Store


async def compose_briefing(
    store: Store, garmin: GarminSource, day: date, language: str = DEFAULT_LANGUAGE
) -> Briefing:
    """The briefing of ``day`` from a fresh Garmin read and the stored plan and history; writes nothing."""
    data = await garmin.fetch(day)
    sessions = tools.sessions_out(store, store.sessions_between(day, day))
    before = day - timedelta(days=1)
    rows = store.sessions_between(before, before)
    yesterday_sessions = tools.sessions_out(store, rows)
    checked_at = store.suggestion_times([row["id"] for row in rows if row["status"] == "planned"])
    load = load_signals(HistoryView(store), store.list_goals("active"), day)
    return build_briefing(
        day,
        data,
        sessions,
        yesterday_sessions=yesterday_sessions,
        checked_at=checked_at,
        language=language,
        load=load,
    )
