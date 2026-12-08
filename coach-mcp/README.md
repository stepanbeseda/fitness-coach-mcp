# coach-mcp (coach memory)

A small MCP server that keeps the coach's state between conversations: goals, constraints (injuries, available
days, equipment), a day-by-day training plan with status, and a notes log. The data lives in an SQLite file on the
`coach-data` volume. It runs as Streamable HTTP (stateless, JSON) on `:8000/mcp` in a private Docker network; MCP
clients reach it only through the gateway (`/coach/mcp`), which sends an internal bearer token
(`/run/secrets/coach_backend_token`). Without the token the server rejects every MCP request (fail closed). The
only services it calls itself are `garmin-mcp` (six read tools, read-only token `garmin_readonly_token`),
`hevy-mcp` (two read tools, internal token `hevy_backend_token`) and, on request, Open-Meteo (weather forecast,
rounded coordinates only). It sends no notification or message anywhere. Every night it stores the daily history
from Garmin and strength workouts from Hevy for trends, the weekly report, correlations and strength progress, and
uses that history to suggest a status for past planned sessions. Nothing is deleted: goals are closed, constraints are marked as resolved, and replaced sessions
stay as `superseded`.

## Tools

| Tool | Type | What it does |
|---|---|---|
| `get_coach_context` | read | active goals (with days left to the target date), active constraints, sessions of the current ISO week, planned sessions of the last 7 days with a suggested status (`to_confirm`) and the latest 10 notes, in one call |
| `get_plan` | read | sessions in a date range (default this week, max. 92 days) and a completion summary: counts of planned / done / skipped / moved, overdue planned sessions, `completion_rate`; past planned sessions carry a suggested status `suggestion` (see Plan reconciliation) |
| `set_goal` | write | creates a goal, or (with `goal_id`) changes the given fields; closed with status `achieved` / `abandoned`; a measurable goal gets a `metric` and a `target_value` (see Goal progress) |
| `set_constraint` | write | creates a constraint (`kind` + title + details), or changes the given fields; status `resolved` once it no longer applies |
| `set_equipment` | write | saves the gym equipment profile: the kinds of equipment the athlete can train with (`barbell`, `dumbbell`, `kettlebell`, `cable`, `machine`, `smith_machine`, `plate`, `band`, `suspension`) and free-text `details` (concrete machines, weight limits); every call replaces the whole profile (see Gym equipment) |
| `check_equipment` | read | checks Hevy exercise titles against the profile: per title the equipment its name states and `allowed` true / false / null; `not_available` and `to_judge` list the titles to replace or to judge |
| `get_exercise_rotation` | read | from the stored Hevy history, per exercise: how many weeks in a row it has been done (`run_weeks`, `change_due`), or how long it has rested (`weeks_since_last`, `can_return`), with its muscle group and the equipment check (see Exercise rotation) |
| `save_plan` | write | saves the plan for one ISO week: replaces planned sessions from today on (the old ones stay as `superseded`), keeps done, skipped, moved and past ones |
| `update_session` | write | sets a session's status (`planned` / `done` / `skipped` / `moved`); `moved` with `new_date` creates a linked planned copy; `done` is refused for a session dated after today; optional note; optional `rpe` 1–10 with `done` (the session effort the athlete stated, counted in `session_load`) |
| `add_note` | write | adds a dated note to the log, optionally linked to a session |
| `get_daily_briefing` | read | today's briefing from current Garmin data: green / yellow / red verdict by fixed rules, the numbers behind it, what is missing, today's plan, the alerts (each with `holds` true / false / null) and `text`, the same briefing rendered in `COACH_LANGUAGE`; writes nothing |
| `get_trends` | read | stored daily Garmin history (HRV, sleep, resting HR, Body Battery, stress, readiness, load, VO2max, activities by sport) for any period by day, week or month: count, mean, minimum, maximum, change |
| `get_weekly_report` | read | one ISO week against the average of the previous four: endurance by sport, sleep, HRV, resting HR, plan completion, strength volume and sets per muscle group from Hevy, new records (including estimated 1RM) and warnings; session load (`session_load`: sRPE × minutes of the done plan sessions for strength and endurance, rated and unrated counts, a four-week baseline, Foster monotony and strain; a `load_monotony` warning above 2.0); a suspect strength day is no record and is listed in `strength.to_check`; plus at most 3 recommendations (`recommendations`: key, source flag and numbers; the coach puts them into words); sections without data have `available: false` |
| `get_strength_progress` | read | estimated 1RM (Epley) per exercise and workout from the stored Hevy history: best set of each training day, best, first and latest value and a plateau flag (`plateau_weeks`, default 4); a day far from its neighbours is `suspect` and listed in `to_check` |
| `search_notes` | read | full-text search in the whole notes log (`get_coach_context` has only the latest 10): all words of the query, newest first, optionally a date range or a session, max. 50 results and a `more` flag |
| `get_goal_progress` | read | progress of every active goal with a metric from the stored history: current value, values 4 and 12 weeks ago, trend per week, projection to the target date and `on_track` (see Goal progress) |
| `list_goals` | read | all goals including achieved (`achieved`) and abandoned (`abandoned`) ones, with status and creation and last-change time |
| `list_constraints` | read | all constraints, active and resolved (`resolved`), with status and creation and last-change time |
| `get_correlations` | read | pairwise correlations between 2–6 metrics from the `get_trends` catalogue: Pearson and Spearman and the number of paired days, optionally with a lag of 0–3 days (metric `a` on day D against `b` on day D + lag); under 14 pairs or for a constant series `available: false`; always with a caveat that correlation is not causation |
| `get_weather_forecast` | read | 7-day Open-Meteo forecast for the home location from `.env` or given coordinates: per day sunrise and sunset, a summary and hourly temperature, apparent temperature, precipitation probability and wind; the best window for outdoor training each day; 30 min cache |

All writes are annotated as not read-only and not destructive; their description contains the sentence "Only after
the athlete confirmed", so the coach proposes them and writes only after confirmation. Dates are `YYYY-MM-DD` in
local time (`TZ`); "today" and the week (Monday to Sunday, ISO) are computed from it.

## Searching notes

`search_notes` searches the whole notes log through an SQLite FTS5 full-text index (`notes_fts`), not just the
latest 10 notes from `get_coach_context`. Every word of the query must appear in the note. Diacritics and case are
ignored (`boli` finds "Bolí"). FTS5 does no stemming, so a different word form does not match (`knees` does not
find "knee", `bolest` does not find "bolí"); search by word prefix instead: `knee*` finds knee and knees, `bol*`
finds bolí, bolest and bolelo. Supported syntax is `"exact phrase"`, `OR`, `NOT` and `prefix*`; a word with
punctuation (`-`, `:`, `,`, `.`, `?`, `'`) goes in double quotes (`"low-carb"`). An invalid query returns a tool
error with this advice (without any text from SQLite). Results are newest first: 20 by default, at most 50,
`more: true` when there are further matches. Optional `start_date` and `end_date` (both inclusive) and
`session_id`; an unknown session is an error. The query is never written to the log.

## Daily briefing

`get_daily_briefing` is the only way to get the briefing; nothing is sent on a schedule. On every call the server
reads the current data from `garmin-mcp` (`get_device_status`, `get_recovery_snapshot`, `get_hrv_trend`,
`list_scheduled_workouts`), adds today's plan from its own memory and computes a verdict without an LLM. The
**worst indicator** decides; a missing value rules out green (at most yellow) and is named in the text. The tool
writes nothing.

| Indicator | Green | Yellow | Red |
|---|---|---|---|
| Readiness (`morning_score`, otherwise `score`) | 70 or more | 40 to 69 | under 40 |
| Last night's HRV vs. the lower bound of the baseline | at least at the bound | below the bound | below the bound 3 or more nights in a row |
| Sleep (in whole minutes) | 7 h or more | 6 to 7 h | under 6 h |
| Body Battery at wake | 50 or more | under 50 | never |

Alerts (each is listed every time it holds):

- HRV below baseline 3 or more nights in a row;
- resting HR 5 or more bpm above the 7-day average;
- acute to chronic load ratio outside Garmin's optimal range (status `LOW`, `HIGH` or `VERY_HIGH`);
- a workout scheduled yesterday in the Garmin calendar was not completed;
- a session planned yesterday in the coach's plan with no activity of the same sport in Garmin (according to the
  plan reconciliation suggestion);
- detraining: an endurance goal is active (a goal with the metric race_5k, race_10k, race_half_marathon,
  race_marathon or vo2max_running) and, over the 14 days up to yesterday, every stored ACWR is below 0.8 (at least
  10 stored values) or the running distance is below half of the usual (the weekly mean of the four weeks before,
  times 2); the line names the condition, its numbers and the goal with the earliest target date;
- load spike: the Hevy working sets of the last 7 days are more than 1.5× the mean of the fully covered 7-day
  windows among the four before (at least 2);
- Garmin is not logged in.

The payload lists every alert as `{"key", "holds"}`, with `holds` true, false or null (unknown: the data for the
condition is missing). Nothing is remembered between calls, so there is no "new" flag: an alert appears in
`alerts` with `holds: true` and as a line of `text` on every call while its condition holds.

Both load alerts read the stored history (Garmin and Hevy), not the fresh Garmin read; with the history off, too
few stored values or no Hevy coverage they are unknown. They never change the verdict.

Both missed-session alerts are held back (unknown) while the watch has not synced since yesterday ended, because
yesterday's activity may not have reached Garmin yet. When the coach's nightly check ran before the watch's last
sync, the missed-session line says so. With the sync time unknown, they are not held back.

A missing HRV baseline (Garmin computes it only after about 3 weeks of wearing the watch) is named like any other
missing value. When sleep or HRV is missing, the text says when the watch last uploaded; a later call, after the
watch has synced, reads the data again and can return a different verdict.

`text` is the briefing as plain text: the first line is the verdict with a coloured circle and the date
(`🟡 YELLOW · morning briefing 7 Oct`, with `⚠️` after the circle when an alert holds), then an empty line and the
body. The whole text is truncated to 4000 bytes, so third-party names in it (session titles, Garmin workout names)
cannot grow the tool result without bound.

`text` is localized: `COACH_LANGUAGE` is `en` (default) or `cs`. Only the words change; the verdict, the rules,
the numbers and the rest of the JSON from `get_daily_briefing` are the same in every language. The catalogue is
in `src/coach_mcp/messages.py`: one `Texts` instance per language, holding the briefing text and the note of the
automatic confirmation (see Plan reconciliation); adding a language means one more `Texts` instance in
`LANGUAGES`. Session titles from the plan and Garmin workout names are shown as stored. Example (English):

```text
🟡 ⚠️ YELLOW · morning briefing 7 Oct

Verdict: yellow – cut volume by 20–30 %, intensity at most RPE 7–8, cardio in zone 2.
Readiness: 61 (yellow)
HRV: missing
Sleep: 6 h 15 min, score 70 (yellow)
Body Battery at wake: missing
Missing: HRV, Body Battery (last sync with Garmin: today 5:12). Without these data the verdict cannot be green.
For full load: readiness at least 70; sleep at least 7 h.
Today in Garmin: Easy run 40 min
Alerts:
- Resting HR 58 bpm, 6 above the 7-day average of 52 bpm.
- Yesterday's scheduled workout was not completed: Intervals 6×800 m.
```

In the code, `src/coach_mcp/compose.py` (`compose_briefing`) reads Garmin and the plan and builds the briefing;
the rules and the rendering are pure functions in `src/coach_mcp/briefing.py`.

The weekly report (`get_weekly_report`) is pull-only in the same way: the coach calls it in the weekly review.
Its `recommendations` (at most 3; key, source flag and numbers, safety first) are put into words by the coach in
claude.ai; the server renders no sentences for them.

## Goal progress

A goal can be measurable: `set_goal` takes a `metric` and a `target_value`. The target is stored in the unit of
the metric (seconds for the race metrics, ml/kg/min for VO2max) and shown in the format it was given.

| `metric` | measured by | target format | allowed target |
|---|---|---|---|
| `race_5k` | Garmin's 5 km race prediction (lower is better) | time `H:MM:SS` or `MM:SS` | 10:00 – 2:00:00 |
| `race_10k` | 10 km prediction | the same | 20:00 – 4:00:00 |
| `race_half_marathon` | half-marathon prediction | the same | 45:00 – 8:00:00 |
| `race_marathon` | marathon prediction | the same | 1:45:00 – 12:00:00 |
| `vo2max_running` | running VO2max from the stored history (higher is better) | a number, e.g. `55` | 20 – 95 |

`1:45` is one minute 45 seconds, so a half-marathon target of 1:45:00 must be written in full. Changing the
metric of a goal that has a target needs a new `target_value` (or an empty string); an empty `metric` clears the
metric and the target. `get_goal_progress` reads only the stored history (the race predictions come from the
nightly history, see below) for every active goal with a metric and returns per goal:
- `current`: the latest stored day, at most 14 days old;
- `weeks_4_ago` and `weeks_12_ago`: the latest stored value in the 7 days up to 28 and 84 days ago;
- `trend_per_week`: least squares over the 12 weeks up to the current value; needs at least 14 values spanning
  4 weeks (`points` says how many were used);
- `projected`: the current value plus the trend, carried to the target date (at most 26 weeks ahead; a race time
  must stay above zero);
- `days_remaining` and `on_track`: the projection reaches `target_value` (a tie counts as on track).

`available: false` comes with the reason `no_recent_value` (no value in the last 14 days) or `too_few_values`.
With `available: true` a reason explains a missing projection or verdict: `no_target_date`, `target_date_passed`,
`target_date_too_far` and `trend_too_steep` come with a `null` projection, `no_target_value` with a projection
and `on_track: null`. Goals without a metric are only counted (`goals_without_metric`).

## Nightly history

Every night (`COACH_HISTORY_TIME`, default 03:30, time zone `TZ`) the server stores daily values from `garmin-mcp`
in the `history_days` table, one row per day: readiness, last night's HRV and the weekly average, sleep (duration,
score), resting HR, Body Battery (highest and lowest), stress, acute and chronic load, load ratio, VO2max and
activity totals by sport (count, duration, distance, training load). The row for day D has the sleep and HRV of
the night that ended on the morning of D, and the activities that started on D. Today is not stored (it is not
complete): a day is loaded for the first time the day after, and then twice more over the next two days to catch a
late watch sync. `get_trends`, `get_weekly_report` and `get_correlations` work on the stored history;
`get_hrv_trend` reaches back only 28 days and `get_body_battery` 31.

Only missing days are filled in, so after a restart it continues where it stopped (progress is given by the stored
data). The first run comes one minute after the service starts and loads `COACH_HISTORY_BACKFILL_DAYS` days back
(default 90): about 471 Garmin Connect calls in 104 `garmin-mcp` calls, with a pause of
`COACH_HISTORY_CALL_DELAY_SECONDS` (15 s) between them, roughly 30 minutes in total. Every following
night it is about 17 calls (one for the race predictions), plus at most 5 answered repair calls (see the last point
below).

- Garmin answers 429 (rate limit): the run stops and retries in an hour, then in 2, 4 and at most 8 hours.
- Garmin is not logged in or `garmin-mcp` does not respond: no calls, next attempt in an hour (at the latest at
  `COACH_HISTORY_TIME`).
- Garmin Connect is down (outage, server without internet): `garmin-mcp` returns an error for every day. After
  three errors in a row the server asks for a day that has already succeeded once; when that one fails too, the
  run ends as `service_error`, the outage is not counted against the days and the next attempt is in 1, 2, 4 and
  at most 8 hours.
- An error that concerns only one day (Garmin returns other days) is counted against that day; a day that fails
  like this three times stays empty (`given_up` in the log). A day that already has data stops being reloaded
  after three errors.
- On a completely empty history the server has no day to compare with and treats three errors in a row as an
  outage; this resolves as soon as the first day succeeds (with the next day at the latest).
- A section that Garmin answered with an error while the rest of the day loaded (for example HRV failed for a
  moment during the first load) is remembered for that day. If it is still missing after the three regular
  loads, the server asks for the day again on later nights: at most 5 such days a night, newest first, and only
  the missing sections are written (stored values stay). A day is no longer asked for once the section loads,
  after three answers in which it failed although it loaded for another day of the same run, or after three
  errors of the whole call. While a section fails for every day (that part of Garmin is down), the days wait
  and nothing is counted. Only days inside `COACH_HISTORY_BACKFILL_DAYS` (default 90) are repaired. Days
  loaded before this version: a section without any value counts as missing, so each such day is asked for
  once; when Garmin answers it without an error (also with no data, for example the watch was not worn), the
  day is complete.

Race predictions: after the Garmin part (when it ended `done` or `partial`) one more call, `get_race_predictions`,
fetches Garmin's daily race predictions (5 km, 10 km, half marathon, marathon, in seconds) for the missing range
into the `race_predictions` table: on the first run the whole `COACH_HISTORY_BACKFILL_DAYS` range, afterwards the
last 3 days before the previous sync up to yesterday (late watch syncs), once per local date. Days Garmin does not
return stay absent. A failed call (any error, an unusable answer) changes no state: the next night asks for the
whole missed range again, nothing is given up and nothing is counted. A rate limit moves the next run like the
Garmin part's. Its log line is
`history status=… part=predictions days=… ms=…` (no line when nothing was due). It is not part of `get_trends`.

Strength workouts from Hevy: after Garmin, the same run loads through `hevy-mcp` the workouts changed since the
last complete run, including edited and deleted ones (`get-workout-events`, 10 per page), and for each exercise
its template once to get the primary muscle group (`get-exercise-template`). Only a per-exercise summary is stored
(working sets, volume in kg, best set and its estimated 1RM by Epley), not individual sets; warm-up sets are not
counted. The first run loads the same `COACH_HISTORY_BACKFILL_DAYS` days back with the same pause between calls
(one call per 10 workouts and one per exercise), the following nights usually one call. Every listing re-reads the
last 3 days to catch late syncs. When Hevy or `hevy-mcp` is down, the Garmin part finishes normally, the strength
data stays uncovered (`available: false`) and the next attempt is in an hour, under a rate limit in 1 to 8
hours; nothing is given up, a failed listing is repeated in full next time and a failed template is retried at
most once a day.

From `garmin-mcp` the server may call only six read tools (`get_device_status`, `get_recovery_snapshot`,
`get_hrv_trend`, `list_scheduled_workouts`, `list_activities`, `get_race_predictions`). The coach code does not call
its write tools, and `garmin-mcp` rejects them with the coach's read-only token before they run. From `hevy-mcp` it
may call only `get-workout-events` and `get-exercise-template`. It tells a Garmin rate limit and a missing
Garmin login from other errors by `garmin-mcp`'s error kind (`rate_limited`, `garmin_auth`; in `_meta` of a failed
call, as `error_kind` in an error section); only an answer without a kind (an older `garmin-mcp`) is read by its
text (`HTTP 429`, `scripts/garmin-login.sh`). `tests/test_garmin_contract.py` feeds the coach's readers the
answers `garmin-mcp` records for its canned payloads (`tests/contract/garmin_answers.json`, the same file as
`garmin-mcp/tests/contract/garmin_answers.json`). A snapshot section in a shape the coach does not know (an object
with keys, none of them known) counts as a section in error: it is stored as missing, repaired like one, and the
run logs `history status=contract_warning sections=…` (section names only).
For each run the log has one line for Garmin:
`history status=… fetched=… failed=… pending=… given_up=… ms=… repaired=… matched=… no_activity=… confirmed=…`
(`repaired` = days whose missing sections loaded in a repair call of this run; `reconcile=error kind=…` when plan
reconciliation fails; `confirmed=N` = sessions marked done by the automatic confirmation, `confirmed=off` with
`COACH_AUTO_CONFIRM_MATCHED` off, `confirmed=error kind=…` when it fails; the history run does not fail because of
it), one for the race predictions
`history status=… part=predictions days=… ms=…` (days stored; only when a call was due) and one for Hevy:
`history status=… part=strength workouts=… deleted=… templates=… failed=… skipped=… ms=…` (no data or values;
`skipped` = events from Hevy that could not be used). The race-prediction and Hevy parts run before plan
reconciliation, so their lines come before the Garmin line in the log. `/healthz` returns
`{"status", "db", "schema_version", "history"}`; `history` is `on`, `off` (`COACH_HISTORY_ENABLED=false`) or
`stopped` (the task ended unexpectedly; `healthcheck.sh` reports it as a problem).

## Plan reconciliation

After every nightly history run the server compares the planned sessions of the last 7 days (excluding today)
with the stored activity totals of the same day and sport (`running`, `cycling`, `swimming`, `strength`;
`mobility` and `other` get no suggestion) and stores a suggestion in the `session_suggestions` table: `matched`
with evidence (sport, number of activities, duration and distance of that sport for the day) or `no_activity`. A
day whose activities have not been loaded yet, or were given up after three errors, has no suggestion. Several
sessions of the same sport on one day: activities are first assigned to sessions already marked `done`, the rest
to planned ones in plan order. A suggestion has `final: false` while the day can still be reloaded (until the third
day after it, late watch sync). The server changes a session's status only with `COACH_AUTO_CONFIRM_MATCHED=true`:
the nightly run then marks done every planned session whose suggestion is `matched` and `final` and links a note
naming the source and the evidence (in the language of `COACH_LANGUAGE`; `src/coach_mcp/confirm.py` builds it);
otherwise `get_plan` and `get_coach_context` show the suggestion only for sessions
in status `planned`, the coach checks it and, after confirmation, writes
`update_session`. A strength session is matched with a strength record from the watch (`strength_training`) or
with a Hevy workout on the same day (evidence `source: hevy` with the number of sets and volume); a day not yet
covered by the Hevy strength history is matched only with the watch. Without the nightly history
(`COACH_HISTORY_ENABLED=false`) no suggestions are made. The briefing names yesterday's planned sessions
with `no_activity` (alert above).

## Gym equipment

The coach should propose only exercises the athlete can do in their gym. The profile has two parts:

- `available`: the kinds of equipment, picked from a fixed list: `barbell`, `dumbbell`, `kettlebell`, `cable`,
  `machine`, `smith_machine`, `plate`, `band`, `suspension`. Bodyweight needs nothing and is always allowed.
- `details`: free text for what the kinds cannot say, e.g. `lat pulldown, leg press, dumbbells up to 40 kg,
  pull-up bar, no squat rack`.

`set_equipment` replaces the whole profile (an empty `available` is a valid profile: bodyweight only);
`get_coach_context` returns it as `equipment`, `null` until the first save. A constraint of kind `equipment` is
still possible for a temporary situation (a week in a hotel gym); the profile is the standing answer.

`check_equipment` takes up to 60 exercise titles as Hevy names them. Hevy's exercise templates, as `hevy-mcp`
returns them, carry no equipment field, but the title names the equipment: usually as the last group in
parentheses (`Lat Pulldown (Cable)`), sometimes as a word (`Kettlebell Curl`). The server reads only that and
never guesses. Per title it returns `equipment` and `allowed`:

| `allowed` | `reason` | Meaning |
|---|---|---|
| `true` | | the kind is in the profile, or the exercise is bodyweight |
| `false` | `not_available` | the title names a kind the profile does not have: the coach replaces the exercise |
| `null` | `unknown_equipment` | the title names no kind, or two (`Pull Up`, `EZ Bar Biceps Curl`): the coach judges it against `details` |
| `null` | `equipment_not_set` | no profile is stored yet: the coach asks what the gym has |

The check is on the kind only. Whether the gym has the concrete machine (`Leg Press (Machine)` when `machine` is
available) is for the coach to judge from `details`; the server cannot tell. The check does not block anything
either: routines are written to Hevy by `hevy-mcp`, which `coach-mcp` does not sit in front of. The coach
instructions make the check a step before every strength proposal.

## Exercise rotation

Doing the same exercises for months stalls progress and gets boring; changing everything every week makes
progress impossible to measure. The rule the coach follows: the 2–4 main compound lifts of a block stay for the
whole block (about 6 weeks), the accessories change with every block, and an accessory does not come back
before a pause. `get_exercise_rotation` gives the counts for that, from the stored Hevy history (the nightly
job; `available: false` before the first complete listing):

- The window is the last `weeks` weeks ending today (default 16, 8–52).
- An exercise is `in_use` while its last session is at most 14 days old. Its run is the unbroken stretch of
  sessions ending there; a gap of more than 14 days starts a new run, so one missed week does not.
  `run_weeks` counts from `run_start` to the last session, and `change_due` is true from `block_weeks` weeks on
  (default 6, 3–12). `run_open: true` means the run starts within 14 days of the window start and may be longer
  than the window shows.
- Every other exercise is `resting`: `weeks_since_last`, and `can_return` from `pause_weeks` weeks on (default
  4, 2–12).
- Each exercise carries `muscle_group`, `sessions`, `last_date` and the equipment check of its title
  (`equipment`, `allowed`, `reason`, as in `check_equipment`).
- `muscle_groups` lists per muscle group the titles `in_use`, `change_due` and `can_return`; an exercise the
  equipment profile rules out is never in `can_return`.

The server only counts. Which exercises are the main lifts is agreed between the coach and the athlete and kept
as a constraint of kind `other` (title `Strength block`, details: the main lifts and the block's end date), so
that it is in `get_coach_context` in every conversation. An exercise never done in the window is not listed: it
is free to use.

## Data

- `goals`: a goal (title, optionally `target`, `target_date`, `target_result`, a measurable `metric` and its
  `target_value`), status `active` / `achieved` / `abandoned`.
- `athlete_constraints`: a constraint of kind `injury` / `limitation` / `availability` / `equipment` / `other`
  with a title and free text, status `active` / `resolved`.
- `gym_equipment`: the one gym equipment profile (the available kinds as a JSON list, free-text details).
- `sessions`: a session with date, type (`running`, `cycling`, `swimming`, `strength`, `mobility`, `other`),
  description and optionally intensity, duration, distance and a link to a Garmin workout or Hevy routine.
  Statuses: `planned`, `done`, `skipped`, `moved` (the original record stays and the copy on the new date points
  to it through `moved_from_id`), `superseded` (replaced by a newer week plan; hidden and not counted in the
  default listing).
- `notes`: dated notes, optionally linked to a session; the full-text index `notes_fts` (SQLite FTS5, insensitive
  to diacritics and case) is filled by a trigger on every note insert.
- `session_suggestions`: suggested status of a planned session (`matched` with evidence or `no_activity`, `final`,
  evaluation date); one row per session, rewritten every night.
- `history_days`: one row per day with values from Garmin (readiness, HRV, sleep, resting HR, Body Battery,
  stress, load, VO2max) and activity totals by sport; when and with how many errors the day was last loaded,
  which Garmin sections are still missing after an error, and when and how often the day was repaired.
- `strength_workouts`: one row per Hevy workout (id, local start date, last-change time in Hevy) with a
  per-exercise summary (template, title, working sets, volume in kg, best set and estimated 1RM); a deleted
  workout stays as a `deleted` marker without exercises.
- `hevy_templates`: Hevy exercise templates (title, type, primary muscle group), or a note that the template does
  not exist in Hevy.
- `hevy_sync`: from where and until when the strength history is complete (last complete run).
- `race_predictions`: Garmin's predicted 5 km, 10 km, half-marathon and marathon times in seconds per day.
- `prediction_sync`: the range the prediction history is complete from and the date of the last complete fetch.

Schema version 12 dropped four tables: `briefing_runs`, `alert_state`, `weekly_reports` and `telegram_inbound`.
They held the state of the removed Telegram push (which briefings and Monday reports were sent, the last state of
each alert, the `getUpdates` offset) and no data of the athlete.

The schema version (now 13) is in `PRAGMA user_version`; migrations are forward-only (an ordered list of SQL scripts, each
in one transaction). An older image refuses to open a newer database so that it does not damage it. Online backups
(`python -m coach_mcp backup`, called by `scripts/backup.sh`) and restore (`python -m coach_mcp restore`): see
`docs/operations.md` (section Backups); the `coach-data` volume is the only copy of this data.

Run `scripts/backup.sh` before moving to an older version.

**Deploying an older version.** When its images are still kept (`scripts/deploy.sh --status` lists them),
`scripts/deploy.sh --rollback <version>`; it refuses while the database is newer than that version's `coach-mcp`
and names the procedure below. Every version these procedures go back to is older than `scripts/deploy.sh`:
check out that commit (`git checkout <commit>`) and start it the way it was started then,
`docker compose up -d --build --no-deps coach-mcp`. Come back with `git checkout main` and `scripts/deploy.sh`.

**Going back to a version without the gym equipment profile** (schema 13 → 12). An older image refuses a database
with schema 13 (`database schema version 13 is newer`). Before deploying the older version, drop the table
`gym_equipment`; the stored profile is lost (write it down first if you want to enter it again), everything else
stays. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 13 or sys.exit(f"schema version {v}, expected 13: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE gym_equipment; PRAGMA user_version = 12; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 12`. Then deploy the older version. When the command prints
`… nothing changed`, the database does not have schema 13 and nothing changed.

**Going back to a version with Telegram** (schema 12 → 11). Run the 13 → 12 procedure above first. An older image refuses a database with schema 12
(`database schema version 12 is newer`). Migration 12 dropped the tables `briefing_runs`, `alert_state`,
`weekly_reports` and `telegram_inbound`, and their content cannot be brought back. Before deploying the older
version, recreate the four tables empty, as version 11 expects them; every goal, constraint, plan, note and history
row stays. The older version then starts with an empty push state. The service must be stopped; run the commands
one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 12 or sys.exit(f"schema version {v}, expected 12: nothing changed"); c.executescript("BEGIN IMMEDIATE; CREATE TABLE briefing_runs (date TEXT PRIMARY KEY, verdict TEXT NOT NULL CHECK (verdict IN ('"'"'green'"'"','"'"'yellow'"'"','"'"'red'"'"')), sent_at TEXT NOT NULL); CREATE TABLE alert_state (key TEXT PRIMARY KEY CHECK (key IN ('"'"'hrv_below_baseline'"'"','"'"'resting_hr_elevated'"'"','"'"'acwr_out_of_range'"'"','"'"'missed_workout'"'"','"'"'garmin_auth'"'"','"'"'missed_planned_session'"'"','"'"'detraining'"'"','"'"'load_spike'"'"')), value INTEGER NOT NULL CHECK (value IN (0, 1)), evaluated_on TEXT NOT NULL, fired_on TEXT); CREATE TABLE weekly_reports (week TEXT PRIMARY KEY CHECK (length(week) = 8), sent_at TEXT NOT NULL); CREATE TABLE telegram_inbound (id INTEGER PRIMARY KEY CHECK (id = 1), bot_id TEXT NOT NULL CHECK (length(bot_id) BETWEEN 1 AND 20), next_update_id INTEGER CHECK (next_update_id IS NULL OR next_update_id >= 0), advanced_at TEXT NOT NULL); PRAGMA user_version = 11; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 11`. Then deploy the older version (the commit before the removal of
Telegram). `scripts/deploy.sh --rollback` refuses this step, because `docker-compose.yml` differs between the two
versions (see `docs/operations.md`, "Versions and rollback"): use a revert PR and `scripts/deploy.sh`. The older
`docker-compose.yml` mounts `secrets/telegram_bot_token` again; if you deleted the file, that version's
`scripts/setup-secrets.sh` creates an empty one. When the command prints `… nothing changed`, the database does
not have schema 12 and nothing changed. On an empty volume it ends with the error `unable to open database file`
and creates nothing. To go back to an even older version, run this 12 → 11 procedure first and then the ones below.

**Going back to a version without session RPE** (schema 11 → 10). An older image refuses a database with schema 11
(`database schema version 11 is newer`). Before deploying the older version, drop the column `sessions.rpe`: the
session efforts recorded with `update_session` are lost, every session, plan, note and history row stays (the RPE
inside the stored Hevy summaries stays too; older versions ignore it). The service must be stopped; run the
commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 11 or sys.exit(f"schema version {v}, expected 11: nothing changed"); c.executescript("BEGIN IMMEDIATE; ALTER TABLE sessions DROP COLUMN rpe; PRAGMA user_version = 10; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 10`. Then deploy the older version (the commit before PR 40; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 11 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 11 → 10 procedure first and then the ones below.

**Going back to a version without the load alerts** (schema 10 → 9). An older image refuses a database with
schema 10 (`database schema version 10 is newer`). Before deploying the older version, delete the alert state of
`detraining` and `load_spike`; every other row stays. After the next upgrade both alerts start without a state and
may fire once more. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 10 or sys.exit(f"schema version {v}, expected 10: nothing changed"); c.executescript("BEGIN IMMEDIATE; DELETE FROM alert_state WHERE key IN ('"'"'detraining'"'"', '"'"'load_spike'"'"'); PRAGMA user_version = 9; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 9`. Then deploy the older version (the commit before PR 38; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 10 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 10 → 9 procedure first and then the ones below.

**Going back to a version without two-way Telegram** (schema 9 → 8). An older image refuses a database with
schema 9 (`database schema version 9 is newer`). Before deploying the older version, drop the table
`telegram_inbound`; every goal, plan, note (those that came from Telegram included), briefing state and history
row stays, only the stored offset is lost. After the next upgrade the inbound part starts like on a first start:
it ignores what Telegram holds at that moment. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 9 or sys.exit(f"schema version {v}, expected 9: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE telegram_inbound; PRAGMA user_version = 8; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 8`. Then deploy the older version (the commit before PR 22; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 9 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 9 → 8 procedure first and then the ones below.

**Going back to a version without goal progress** (schema 8 → 7). An older image refuses a database with
schema 8 (`database schema version 8 is newer`). Before deploying the older version, drop the three new tables
(`weekly_reports`, `prediction_sync`, `race_predictions`) and the two goal columns (`target_value` first, then
`metric`: `target_value` has a check that names `metric`); every goal, plan, note, briefing state and history row
stays, only the goal metrics and targets and the prediction history are lost (the history is fetched again in one
call after the next upgrade, within `COACH_HISTORY_BACKFILL_DAYS`). The service must be stopped; run the commands
one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 8 or sys.exit(f"schema version {v}, expected 8: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE weekly_reports; DROP TABLE prediction_sync; DROP TABLE race_predictions; ALTER TABLE goals DROP COLUMN target_value; ALTER TABLE goals DROP COLUMN metric; PRAGMA user_version = 7; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 7`. Then deploy the older version (the commit before PR 14; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 8 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 8 → 7 procedure first and then the ones below.

**Going back to a version without history repair** (schema 7 → 6). An older image refuses a database with
schema 7 (`database schema version 7 is newer`). Before deploying the older version, drop only the three repair
columns of `history_days` (`recovery_missing`, `recovery_repairs`, `recovery_repaired_on`); every value stays,
including those a repair filled in. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 7 or sys.exit(f"schema version {v}, expected 7: nothing changed"); c.executescript("BEGIN IMMEDIATE; ALTER TABLE history_days DROP COLUMN recovery_repaired_on; ALTER TABLE history_days DROP COLUMN recovery_repairs; ALTER TABLE history_days DROP COLUMN recovery_missing; PRAGMA user_version = 6; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 6`. Then deploy the older version (the commit before PR 18; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 7 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run the 8 → 7 procedure above, then this 7 → 6 one, then the ones below. When the newer
version is deployed again, its migration marks the missing sections anew (see "Nightly history").

**Going back to a version without note search** (schema 6 → 5). An older image refuses a database with schema 6
(`database schema version 6 is newer`). Before deploying the older version, drop only the full-text index of the
notes (the `notes_fts` table and the `notes_fts_insert` trigger); goals, constraints, plan, notes, briefing state
and history stay, and the index is rebuilt from all notes after the newer version is deployed again. The service
must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 6 or sys.exit(f"schema version {v}, expected 6: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TRIGGER notes_fts_insert; DROP TABLE notes_fts; PRAGMA user_version = 5; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 5`. Then deploy the older version (the commit before PR 15; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 6 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 6 → 5 procedure first and then the ones below.

**Going back to a version without strength history** (schema 5 → 4). An older image refuses a database with
schema 5 (`database schema version 5 is newer`). Before deploying the older version, drop only the strength
history tables; goals, constraints, plan, notes, briefing state and Garmin history stay (the server reloads the
strength history from Hevy after the newer version is deployed again). The service must be stopped; run the
commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 5 or sys.exit(f"schema version {v}, expected 5: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE strength_workouts; DROP TABLE hevy_templates; DROP TABLE hevy_sync; PRAGMA user_version = 4; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 4`. Then deploy the older version (the commit before PR 09; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 5 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back further, run this 5 → 4 procedure first and then the following ones.

**Going back to a version without plan reconciliation** (schema 4 → 3). An older image refuses a database with
schema 4 (`database schema version 4 is newer`). Before deploying the older version, drop only the suggestions
table; goals, constraints, plan, notes, briefing state and history stay. The `alert_state` table keeps its
extended key check (and the `missed_planned_session` row); the older version ignores it and migration 4 runs again
after the newer version is deployed. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 4 or sys.exit(f"schema version {v}, expected 4: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE session_suggestions; PRAGMA user_version = 3; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 3`. Then deploy the older version (the commit before PR 13; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 4 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
back to an even older version, run this 4 → 3 procedure first and then the following ones.

**Going back to a version without history** (schema 3 → 2). An older image refuses a database with schema 3
(`database schema version 3 is newer`). Before deploying the older version, drop only the history table; goals,
constraints, plan, notes and briefing state stay (the server reloads the history from Garmin after the newer
version is deployed again). The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 3 or sys.exit(f"schema version {v}, expected 3: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE history_days; PRAGMA user_version = 2; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 2`. Then deploy the older version (the commit before PR 05; see
"Deploying an older version" above). When it prints `… nothing changed`, the database does not have schema 3 and
nothing changed. On an empty volume it ends with the error `unable to open database file` and creates nothing. To go
all the way back to the version without the briefing (schema 1), run this 3 → 2 procedure first and then the following
2 → 1.

**Going back to a version without the morning briefing** (schema 2 → 1). An older image refuses a database with
schema 2 (`database schema version 2 is newer`). Before deploying the older version, drop only the briefing
tables; goals, constraints, plan and notes stay. The service must be stopped; run the commands one at a time:

```bash
docker compose stop coach-mcp
docker compose run --rm --no-deps -T --entrypoint python coach-mcp -c 'import sqlite3, sys; c = sqlite3.connect("file:/data/coach/coach.db?mode=rw", uri=True); v = c.execute("PRAGMA user_version").fetchone()[0]; v == 2 or sys.exit(f"schema version {v}, expected 2: nothing changed"); c.executescript("BEGIN IMMEDIATE; DROP TABLE alert_state; DROP TABLE briefing_runs; PRAGMA user_version = 1; COMMIT;"); print("schema version", c.execute("PRAGMA user_version").fetchone()[0])'
```

The second command must print `schema version 1`. Then deploy the older version (the older commit; see "Deploying an
older version" above). When it prints `… nothing changed`, the database does not have schema 2 and nothing changed. On
an empty volume it ends with the error `unable to open database file` and creates nothing.

## Weather

`get_weather_forecast` calls `GET https://api.open-meteo.com/v1/forecast` with the parameters `latitude`,
`longitude`, `hourly=temperature_2m,apparent_temperature,precipitation_probability,wind_speed_10m`,
`daily=sunrise,sunset`, `timezone=auto` (times are local to the location), `forecast_days=7` and units °C and
km/h. The coordinates come from `.env` (`COACH_HOME_LATITUDE`, `COACH_HOME_LONGITUDE`) or from the arguments (both;
they take precedence, for travel) and are rounded to two decimal places (about 1 km) before sending; nothing else
is sent. The response is limited to 512 KiB and validated (shape, times, numbers); a value that is not a finite
number is `null`.

Best window for outdoor training (`best_outdoor_windows`, at most one per day):

| Condition | Limit (inclusive) |
|---|---|
| daylight | at least 30 minutes of the hour between sunrise and sunset |
| hour not started yet | the start of the hour is not before the current local time |
| apparent temperature | −5 to 25 °C |
| precipitation probability | at most 30 % |
| wind | at most 25 km/h |
| choice | longest continuous run of hours; on a tie the lower maximum precipitation probability, then the earlier one |

Cache: the response is kept in memory for 30 minutes per rounded coordinates (at most 16 locations, the oldest is
dropped); errors are not cached and after 30 minutes it is fetched again. The shape of the answer (days from
today, windows that have not started yet) is computed on every call from the current time.

Errors are short and contain no coordinates: `No home location configured: …` (no location in `.env` and no
arguments), `Give both latitude and longitude, or neither.`, `latitude must be between -90 and 90 and longitude
between -180 and 180.` (direct calls only; the tool schema rejects it earlier), `Weather service timed out.` (one
read 10 s, the whole call 20 s), `Weather service unreachable (<error class>).`, `Weather service answered HTTP
<code>.` and `Weather service returned an unexpected response.` The log has only `weather status=fetched|error
reason=…` lines (result, code, duration, error class name), never coordinates.

Weather data: [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0 licence).

## Configuration (env)

| Variable | Default | Meaning |
|---|---|---|
| `COACH_MCP_DB_PATH` | `/data/coach/coach.db` | SQLite file (absolute path, the directory must exist) |
| `COACH_MCP_BEARER_TOKEN_FILE` | `/run/secrets/coach_backend_token` | internal token from the gateway (min. 16 characters) |
| `COACH_MCP_HOST` | `0.0.0.0` | address the server listens on |
| `COACH_MCP_PORT` | `8000` | port (1 to 65535) |
| `TZ` | `Europe/Prague` | what "today" means; in compose it is set through `ATHLETE_TZ` in `.env` |
| `COACH_LANGUAGE` | `en` | language of the briefing `text` and of the automatic confirmation note: `en` or `cs` (case-insensitive); see Daily briefing |
| `COACH_MCP_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`; logs: only the tool name, result and duration, never arguments or stored texts |
| `COACH_MCP_ALLOWED_HOSTS` | *(empty)* | enables Host header checking (e.g. `coach-mcp:8000`) |
| `COACH_GARMIN_MCP_URL` | `http://garmin-mcp:8000/mcp` | address of `garmin-mcp` (ends with `/mcp`) |
| `COACH_GARMIN_TOKEN_FILE` | `/run/secrets/garmin_readonly_token` | read-only token for `garmin-mcp` (min. 16 characters); `garmin-mcp` rejects write tools with it |
| `COACH_HEVY_MCP_URL` | `http://hevy-mcp:3000/mcp` | address of `hevy-mcp` (ends with `/mcp`) |
| `COACH_HEVY_TOKEN_FILE` | `/run/secrets/hevy_backend_token` | internal token for `hevy-mcp` (min. 16 characters); without it the strength history is not loaded, the Garmin part keeps running |
| `COACH_AUTO_CONFIRM_MATCHED` | `false` | Nightly automatic confirmation (true / false): mark done the planned sessions whose suggestion is matched and final, with a note; never skipped; effective only with the history on |
| `COACH_HISTORY_ENABLED` | `true` | nightly history from Garmin and Hevy (`true` / `false`) |
| `COACH_HISTORY_TIME` | `03:30` | when (`HH:MM`, `TZ`) |
| `COACH_HISTORY_BACKFILL_DAYS` | `90` | how many days back to load (1 to 366) |
| `COACH_HISTORY_CALL_DELAY_SECONDS` | `15` | pause between calls to `garmin-mcp` and `hevy-mcp` (1 to 600 s) |
| `COACH_HOME_LATITUDE` | *(empty)* | latitude of the home location for `get_weather_forecast` (decimal degrees, −90 to 90, rounded to two decimal places); only together with the longitude; never logged |
| `COACH_HOME_LONGITUDE` | *(empty)* | longitude (−180 to 180), otherwise the same |

An invalid value stops startup with an error (the container does not start) instead of failing later in a tool.
The variables of the removed Telegram push (`COACH_TELEGRAM_*`, `COACH_BRIEFING_*`, `COACH_WEEKLY_PUSH`) are no
longer read; a line left in an old `.env` is harmless.

The command line is `python -m coach_mcp [backup | restore [PATH]]`; without an argument it starts the server.

## Development

```bash
docker build --target test coach-mcp
```

The test stage runs `ruff check src tests`, `mypy` (strict mode, `src/`; both configured in `pyproject.toml`)
and the tests on every build (no network, SQLite in a temporary directory, a fixed date 2026-10-07 and a fake clock
instead of real time; fake backends stand in for Garmin, Hevy and Open-Meteo).
Local time (the zone from `TZ`, today, a clock time on a given day) comes only from `src/coach_mcp/clock.py`; `tests/test_clock.py` fails when another module builds local time itself.
Dependency locks (`requirements.lock`, `requirements-dev.lock`) are regenerated only through
`scripts/lock-deps.sh`.

The stored history has one read side: `src/coach_mcp/history_view.py` turns the rows of the nightly job into
day values (recovery values, parsed activity totals with their settled flag, Hevy strength days with the
coverage, race predictions) and owns the date-range defaults and limits; `get_trends`, `get_weekly_report`,
`get_correlations`, `get_goal_progress`, `get_strength_progress` and the plan reconciliation read only through
it. The tests of those tools build view values (`tests/view_values.py`); `tests/test_history_golden.py` compares
their JSON with the output recorded before the view existed (`tests/history_golden.json`).
