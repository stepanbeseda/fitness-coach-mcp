"""Exercise rotation: which exercises the athlete has been repeating, and which have rested long enough to return.

Read from the stored Hevy history (the nightly job), per exercise template. An exercise is ``in_use`` while its last
session is at most ``GAP_DAYS`` days old; its run is the unbroken stretch of sessions that ends there (a gap of more
than ``GAP_DAYS`` days starts a new run, so one missed week does not). A run of ``block_weeks`` weeks or more is due
for a change. Any other exercise is ``resting`` and can return once ``pause_weeks`` weeks have passed. Which
exercises are the main lifts of a block is the coach's and the athlete's decision; the server only counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from . import equipment
from .history_view import UNKNOWN_GROUP, DayStrength, HistoryReader, HistoryView
from .store import Store

GAP_DAYS = 14


def _entry(
    tid: str,
    title: str | None,
    group: str,
    days: Sequence[date],
    *,
    start: date,
    end: date,
    block_weeks: int,
    pause_weeks: int,
    available: Sequence[str] | None,
) -> dict[str, Any]:
    last = days[-1]
    run_start = last
    for day in reversed(days[:-1]):
        if (run_start - day).days > GAP_DAYS:
            break
        run_start = day
    run_weeks = (last - run_start).days // 7 + 1
    out: dict[str, Any] = {"template_id": tid, "title": title, "muscle_group": group}
    if title is None:
        out.update(equipment=None, allowed=None, reason="unknown_equipment" if available is not None else "equipment_not_set")
    else:
        checked = equipment.check([title], available)[0]
        out.update({k: v for k, v in checked.items() if k != "title"})
    out.update(sessions=len(days), last_date=last.isoformat())
    if (end - last).days <= GAP_DAYS:
        out.update(
            status="in_use",
            run_start=run_start.isoformat(),
            run_weeks=run_weeks,
            # The run may be older than the window shows: its first session lies within a gap of the window start.
            run_open=(run_start - start).days <= GAP_DAYS,
            change_due=run_weeks >= block_weeks,
        )
    else:
        weeks_since = (end - last).days // 7
        out.update(status="resting", weeks_since_last=weeks_since, can_return=weeks_since >= pause_weeks)
    return out


def rotation(
    totals: Mapping[date, DayStrength],
    groups: Mapping[str, str],
    *,
    start: date,
    end: date,
    block_weeks: int,
    pause_weeks: int,
    available: Sequence[str] | None,
) -> list[dict[str, Any]]:
    """One entry per exercise of ``totals``: those in use first (longest run first), then the resting ones
    (latest first). Pure."""
    days: dict[str, list[date]] = {}
    titles: dict[str, str | None] = {}
    for day in sorted(totals):
        for tid, entry in totals[day].exercises.items():
            days.setdefault(tid, []).append(day)
            if entry["title"] is not None:
                titles[tid] = entry["title"]  # the latest title wins
    entries = [
        _entry(
            tid,
            titles.get(tid),
            groups.get(tid, UNKNOWN_GROUP),
            days[tid],
            start=start,
            end=end,
            block_weeks=block_weeks,
            pause_weeks=pause_weeks,
            available=available,
        )
        for tid in days
    ]

    def order(e: dict[str, Any]) -> tuple[Any, ...]:
        if e["status"] == "in_use":
            return (0, -e["run_weeks"], e["run_start"], e["title"] or "", e["template_id"])
        return (1, e["weeks_since_last"], -e["sessions"], e["title"] or "", e["template_id"])

    return sorted(entries, key=order)


def _by_group(entries: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """Per muscle group the titles to keep an eye on: in use, due for a change, and allowed ones that can return."""
    out: dict[str, dict[str, list[str]]] = {}
    for e in entries:
        name = e["title"] or e["template_id"]
        group = out.setdefault(e["muscle_group"], {"in_use": [], "change_due": [], "can_return": []})
        if e["status"] == "in_use":
            group["in_use"].append(name)
            if e["change_due"]:
                group["change_due"].append(name)
        elif e["can_return"] and e["allowed"] is not False:
            group["can_return"].append(name)
    return dict(sorted(out.items()))


def get_exercise_rotation(
    store: Store,
    today: date,
    *,
    weeks: int,
    block_weeks: int,
    pause_weeks: int,
    history: HistoryReader | None = None,
) -> dict[str, Any]:
    start = today - timedelta(days=7 * weeks - 1)
    view = history if history is not None else HistoryView(store)
    hist = view.strength(start, today)
    head: dict[str, Any] = {
        "start": start.isoformat(),
        "end": today.isoformat(),
        "block_weeks": block_weeks,
        "pause_weeks": pause_weeks,
    }
    cov = hist.coverage
    if cov is None:
        return {
            **head,
            "available": False,
            "reason": "strength history from Hevy has not been collected yet",
            "coverage": None,
            "exercises": [],
            "muscle_groups": {},
        }
    profile = store.gym_equipment()
    entries = rotation(
        hist.days,
        hist.groups,
        start=start,
        end=today,
        block_weeks=block_weeks,
        pause_weeks=pause_weeks,
        available=None if profile is None else profile["available"],
    )
    return {
        **head,
        "available": True,
        "coverage": {"from": cov.first.isoformat(), "through": cov.through.isoformat()},
        "equipment_set": profile is not None,
        "exercises": entries,
        "muscle_groups": _by_group(entries),
    }
