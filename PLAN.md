# Server Agent — plan

A daily job that checks the home server's health and reports to Telegram. It uses an LLM
to diagnose critical problems.

## Flow

1. Run `bin/server-health --json` and parse the output into a pydantic `HealthReport`.
2. Pick a path based on `overall_status`:
   - **OK:** send a short summary to Telegram (the same fields as the login summary). No LLM call.
   - **WARNING:** send the summary plus the list of warnings. No LLM call.
   - **CRITICAL:**
     1. Run the full report (`server-health --no-color`).
     2. Gather context for the problems:
        - `docker logs --tail 50` for each unhealthy container
        - `systemctl status` for each failed unit
     3. Send the JSON, the full report and the context to OpenRouter (Gemini Flash).
     4. Parse the structured reply into a pydantic `Diagnosis`.
     5. Send the criticals and the diagnosis to Telegram.
3. If any step fails (bad JSON, script crash, OpenRouter error), send a Telegram message with
   the error, so a failed run doesn't look like a quiet healthy day. If the LLM call fails,
   still send the criticals without the diagnosis.

## Decisions

- **LLM scope:** the LLM diagnoses from the health output plus a fixed set of context
  commands. It doesn't get tools and doesn't loop.
- **LLM only for criticals:** warnings such as pending updates or a required reboot are
  reported as-is.
- **Model:** `google/gemini-3.8-flash`, which can be overridden with `OPENROUTER_MODEL`.
- **No new checks:** Twingate status is out of scope. Kopia *was* out of scope too, until a
  2026-12-22 audit found the backup section had been reporting `OK` for months while checking
  nothing: it read a Minecraft log at a path that no longer existed and never looked at Kopia at
  all. Backup state is now checked properly (see "Backup checks" in `bin/server-health`).
- **Parse the JSON, not the text:** `--json` exposes the same data as `--summary`, so pydantic
  validates real data instead of scraped text.

## Layout

```
server_agent/
  __main__.py   orchestration, top-level error reporting
  config.py     pydantic-settings (.env)
  models.py     HealthReport, Diagnosis
  health.py     runs server-health and context commands
  llm.py        OpenRouter client with structured output and retries
  telegram.py   sendMessage, splits messages over 4096 chars
  messages.py   formats Telegram messages
tests/          fixtures and unit tests for parsing, routing and formatting
```

## Config (`.env`)

| Variable | Notes |
|---|---|
| `OPENROUTER_API_KEY` | Same key as research_gaps |
| `OPENROUTER_MODEL` | Default `google/gemini-3.8-flash` |
| `TELEGRAM_BOT_TOKEN` | From @BotFather `/newbot` |
| `TELEGRAM_CHAT_ID` | Message the bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` |
| `SERVER_HEALTH_CMD` | Default `bin/server-health` in the repo |

## Scheduling

User crontab, once a day:

```
0 8 * * * cd /home/jp-admin/projects/server-agent && /home/linuxbrew/.linuxbrew/bin/uv run python -m server_agent >> agent.log 2>&1
```

`--dry-run` prints the message instead of sending it.
