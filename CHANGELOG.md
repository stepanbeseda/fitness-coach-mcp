# Changelog

## Unreleased

`scripts/healthcheck.sh`: no more false Funnel alerts.

- The public path is checked through every Funnel relay address in DNS, in up to two rounds, instead of one try of
  the first address. A problem is reported only when no relay answers; a wrong HTTP code is still reported at once.

Exercise rotation in `coach-mcp`.

- New read tool `get_exercise_rotation`: per exercise of the stored Hevy history the length of its current run
  (`change_due` after a block of about 6 weeks) or its rest (`can_return` after a pause of 4 weeks), with the
  muscle group and the equipment check. The coach instructions keep the main lifts for a block and rotate the
  accessories: paste the new [docs/coach-instructions.md](docs/coach-instructions.md) into the claude.ai Project.
  No schema change.

Gym equipment profile in `coach-mcp`.

- New tools `set_equipment` (write; the kinds of equipment the athlete can train with and free-text details) and
  `check_equipment` (read; Hevy exercise titles against the profile). `get_coach_context` returns the profile as
  `equipment` (`null` until it is saved). The coach instructions make the check a step before every strength
  proposal: paste the new [docs/coach-instructions.md](docs/coach-instructions.md) into the claude.ai Project.
- Coach database schema: version 13 (new table `gym_equipment`). Going back: the 13 → 12 procedure in
  [coach-mcp/README.md](coach-mcp/README.md).

Telegram is removed (decided on 2026-12-07; see section 1 of
[docs/development-plan.md](docs/development-plan.md)). There is no push channel any more.

- Removed: the scheduled morning push, the Monday report message, the two-way bot (`/today`, `/dnes`, `/plan`,
  `/done <id>`, `/skip <id>`, free text as a note) and the confirmation buttons under the morning message.
  `coach-mcp` makes no call to `api.telegram.org`.
- The briefing and the weekly report are pull-only tools. `get_daily_briefing` returns the briefing as a top-level
  `text` (it was `push: {text}`); each alert is `{"key", "holds"}` and is listed every time it holds (the `new`
  flag is gone; nothing is remembered between calls). `get_weekly_report` and `get_goal_progress` are unchanged in
  content. Sessions are confirmed through the coach in claude.ai or by the opt-in `COACH_AUTO_CONFIRM_MATCHED`.
- Coach database schema: version 12. Migration 12 drops the tables `briefing_runs`, `alert_state`,
  `weekly_reports` and `telegram_inbound` (the state of the removed push; no goals, constraints, plan, notes or
  history). Their content cannot be brought back. An older `coach-mcp` refuses the database; see "Going back to a
  version with Telegram" (12 → 11) in [coach-mcp/README.md](coach-mcp/README.md).
- Secrets: `telegram_bot_token` is no longer mounted or created. New and optional: `ntfy_token`
  (`scripts/setup-secrets.sh ntfy-token`); the commands `telegram-token` and `telegram-chat-id` are gone.
- Removed `.env` keys: `COACH_TELEGRAM_CHAT_ID`, `COACH_TELEGRAM_INBOUND`, `COACH_BRIEFING_TIME`,
  `COACH_BRIEFING_CUTOFF`, `COACH_BRIEFING_RETRY_MINUTES`, `COACH_WEEKLY_PUSH` (and the variable
  `COACH_TELEGRAM_TOKEN_FILE` of `coach-mcp`). A line left in `.env` is harmless. New `.env` key:
  `HEALTHCHECK_NTFY_URL`.
- Operations alerts: `scripts/healthcheck.sh --notify` posts to the ntfy topic of `HEALTHCHECK_NTFY_URL` instead
  of the Telegram chat; see "Operations alerts" in [docs/operations.md](docs/operations.md). The checks "morning
  briefing" and "two-way Telegram" are gone, and so are the keys `scheduler` and `inbound` of `coach-mcp`'s
  `/healthz`.
- Nightly history: the briefing window is gone. The job no longer pauses between 06:30 and 09:30, has no `paused`
  outcome and no `config_warning` log line, and `COACH_HISTORY_TIME` can be any time.
- Removed CLI commands: `python -m coach_mcp send-briefing` and `send-weekly-report`. The CLI is
  `python -m coach_mcp [backup | restore [PATH]]`.
- Upgrading:
  1. `git pull --ff-only`, then `scripts/deploy.sh`. The database migrates to version 12 on start.
  2. Optional clean-up afterwards: delete `secrets/telegram_bot_token`, remove the `COACH_TELEGRAM_*`,
     `COACH_BRIEFING_*` and `COACH_WEEKLY_PUSH` lines from `.env`, and revoke the bot token in BotFather
     (`/revoke`) or delete the bot.
  3. If the healthcheck cron line uses `--notify`: set `HEALTHCHECK_NTFY_URL` in `.env` (and optionally run
     `scripts/setup-secrets.sh ntfy-token`). Until then every `--notify` run exits 1 with
     "HEALTHCHECK_NTFY_URL is not set".
  4. A rollback to a version before this change needs the 12 → 11 procedure first.

## 0.2.0

The release of the architecture-review batch of 2026-10-18 (PR 30 to PR 35 in
[docs/development-plan.md](docs/development-plan.md)).

- Coach database schema: version 9 (unchanged). An older `coach-mcp` refuses it; see "Going back to a version
  without …" in [coach-mcp/README.md](coach-mcp/README.md).
- Secrets (files in `secrets/`, created by `scripts/setup-secrets.sh`): `ts_authkey`, `gateway_password_hash`,
  `gateway_totp_secret`, `hevy_api_key`, `hevy_backend_token`, `garmin_backend_token`, `garmin_readonly_token`,
  `coach_backend_token`, `telegram_bot_token`. None is new in this version.
- New `.env` keys: `FCM_VERSION` and `FCM_PREVIOUS_VERSION`, written by `scripts/deploy.sh`.
- Deploys: `scripts/deploy.sh` replaces `docker compose` with `--build`; images are tagged with the commit
  and the previous ones are kept for `scripts/deploy.sh --rollback`. `gateway/config.toml` is no longer
  mounted; it ships inside the gateway image. Moving from 0.1.0: [docs/operations.md](docs/operations.md),
  "First deploy with scripts/deploy.sh".

## 0.1.0

Everything before 0.2.0: PR 01 to PR 29 in [docs/development-plan.md](docs/development-plan.md).
