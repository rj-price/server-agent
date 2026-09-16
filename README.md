# server-agent

A daily health check for a home server that reports to Telegram. If the server is healthy,
you get a short summary. If something is critical, an LLM (via OpenRouter) reads the health
report and relevant logs and tells you what's wrong and how to fix it.

It wraps the `server-health` script in [`bin/`](bin/server-health), which can also be
swapped for any command that meets the [health command contract](#health-command-contract). It uses only Python, pydantic and
httpx; there is no agent framework.

## What it sends

| Status | LLM call | Message |
|---|---|---|
| `OK` | No | CPU, load, temperature, RAM, containers, root disk |
| `WARNING` | No | The summary plus each warning |
| `CRITICAL` | Yes | Each critical, a diagnosis (cause and fix per problem), then the summary |
| Run failed | No | The error, so a broken run isn't mistaken for a quiet day |

If the LLM call fails on a critical run, the criticals are still sent, along with a note
that the diagnosis failed.

Example critical message:

```
🚨 home-server: CRITICAL (2026-09-15 06:53:45)

Critical:
• Backup drive (/mnt/backup) is NOT mounted!

🔎 Diagnosis: Backup drive unmounted due to disk synchronisation failure.

1. The backup drive (/mnt/backup) is not mounted.
Cause: The kernel reported 'Synchronize Cache failed' for sdb, pointing to a disk or connection fault.
Fix: Check the drive's physical connection, look at `journalctl -k`, then try `sudo mount /mnt/backup`.

CPU: 18.5% | Load: 0.58 | Temp: 52.0°C
...
```

## How it works

1. Runs `server-health --json` and validates the output against a pydantic `HealthReport`.
2. For `CRITICAL` only, it also:
   1. runs the full text report (`server-health --no-color`)
   2. collects `docker logs --tail 50` for each unhealthy container
   3. collects `systemctl status` for each failed systemd unit
3. Sends all of that to OpenRouter with a strict JSON schema. The reply is validated as a
   pydantic `Diagnosis`. Rate limits, network errors and invalid output are retried
   3 times with backoff.
4. Sends the message to Telegram as plain text, split if it exceeds 4096 characters.

```
bin/
  server-health standalone health script (stdlib only): dashboard, --summary, --json
server_agent/
  __main__.py   orchestration and top-level error reporting
  config.py     settings from .env (pydantic-settings)
  models.py     HealthReport, Diagnosis
  health.py     runs server-health and the context commands
  llm.py        OpenRouter structured-output client
  messages.py   message formatting
  telegram.py   sendMessage
```

See [PLAN.md](PLAN.md) for the design decisions.

## Setup

You need [uv](https://docs.astral.sh/uv/), Python 3.12+, an [OpenRouter](https://openrouter.ai/keys)
API key and a Telegram bot.

```bash
git clone https://github.com/rj-price/server-agent.git
cd server-agent
uv sync
cp .env.example .env
```

Fill in `.env`:

| Variable | Default | Notes |
|---|---|---|
| `OPENROUTER_API_KEY` | required | |
| `OPENROUTER_MODEL` | `google/gemini-2.5-flash` | Must be a model that supports structured outputs |
| `TELEGRAM_BOT_TOKEN` | required | Message [@BotFather](https://t.me/BotFather) and send `/newbot` |
| `TELEGRAM_CHAT_ID` | required | Send the bot a message, then read `chat.id` from `https://api.telegram.org/bot<TOKEN>/getUpdates` |
| `SERVER_HEALTH_CMD` | `bin/server-health` | Path to your health command |

Test it:

```bash
uv run python -m server_agent --dry-run   # print the message
uv run python -m server_agent             # send it
```

## Scheduling

Add a user crontab entry (`crontab -e`). Use the full path to `uv`, because cron runs with a
minimal `PATH`:

```
0 8 * * * cd /path/to/server-agent && /path/to/uv run python -m server_agent >> agent.log 2>&1
```

The user running the job needs permission to run `docker logs` (for example, membership of
the `docker` group).

## server-health

`bin/server-health` also works on its own. It uses only the standard library and needs
`docker`, `systemctl` and `sensors` for the relevant sections.

```bash
bin/server-health              # full dashboard
bin/server-health --summary    # short summary, e.g. on login
bin/server-health --json       # what the agent reads
bin/server-health --watch 3    # live refresh
```

To use it from anywhere, symlink it onto your `PATH`, e.g.
`ln -s "$PWD/bin/server-health" ~/bin/server-health`. Some checks are specific to this
server: the `/mnt/backup` and `/mnt/media` mounts, and the Minecraft backup log path.

## Health command contract

`SERVER_HEALTH_CMD` must support two invocations:

- `--json`: prints JSON to stdout. The exit code is ignored.
- `--no-color`: prints the full human-readable report. This is only used on critical runs,
  as LLM context.

These are the JSON fields the agent reads. Any other fields are ignored.

```jsonc
{
  "timestamp": "2026-09-15 06:53:45",
  "hostname": "home-server",
  "overall_status": "OK",            // OK | WARNING | CRITICAL
  "warnings": [], "criticals": [],   // human-readable strings
  "load": {"load_1m": 0.58, "cpu_count": 12},
  "cpu": {"usage_perc": 9.7},
  "temperatures": {"cpu_package_temp": 46.0},   // may be null
  "memory": {"ram_total": 0, "ram_used": 0, "ram_used_perc": 57.4, "swap_used_perc": 4.2},  // bytes
  "disks": [{"mount": "/", "avail": 0, "used_perc": 62.1}],
  "docker": {
    "counts": {"total": 32, "running": 27, "unhealthy": 0},
    "containers": [{"name": "web", "state": "running", "status": "Up 2 hours (healthy)", "health": "healthy"}]
  },
  "failed_units": [],
  "updates": {"total_updates": 0, "security_updates": 0, "reboot_required": false}
}
```

## Tests

```bash
uv run pytest
```

The tests cover parsing, which statuses trigger an LLM call, the fallback when the LLM
fails, the strict schema and message splitting. They make no network calls.

## Licence

[MIT](LICENSE)
