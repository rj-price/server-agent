"""Runs server-health and the context commands gathered for critical problems."""

import subprocess

from server_agent.models import HealthReport

HEALTH_TIMEOUT = 120
CONTEXT_TIMEOUT = 30


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def get_health_report(health_cmd: str) -> tuple[HealthReport, str]:
    """Returns the parsed report and the raw JSON (passed to the LLM as-is)."""
    # --json exits 1/2 on warnings/criticals, so the return code is not an error signal
    proc = _run([health_cmd, "--json"], HEALTH_TIMEOUT)
    if not proc.stdout.strip():
        raise RuntimeError(f"server-health produced no output (exit {proc.returncode}): {proc.stderr[:500]}")
    return HealthReport.model_validate_json(proc.stdout), proc.stdout


def get_full_report(health_cmd: str) -> str:
    return _run([health_cmd, "--no-color"], HEALTH_TIMEOUT).stdout


def _command_output(cmd: list[str]) -> str:
    try:
        proc = _run(cmd, CONTEXT_TIMEOUT)
        return (proc.stdout + proc.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(failed to run: {e})"


def gather_context(report: HealthReport) -> dict[str, str]:
    """Collects logs and status output for the unhealthy containers and failed units."""
    context = {}
    for name in report.unhealthy_containers:
        cmd = ["docker", "logs", "--tail", "50", name]
        context[" ".join(cmd)] = _command_output(cmd)
    for unit in report.failed_units:
        cmd = ["systemctl", "status", "--no-pager", "--lines", "30", unit]
        context[" ".join(cmd)] = _command_output(cmd)
    return context
