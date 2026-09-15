"""Formats the Telegram messages."""

from server_agent.models import Diagnosis, HealthReport

ICONS = {"OK": "✅", "WARNING": "⚠️", "CRITICAL": "🚨"}


def _gib(n: float) -> str:
    return f"{n / 1024**3:.1f} GiB"


def _vitals(report: HealthReport) -> list[str]:
    temp = f"{report.temperatures.cpu_package_temp:.1f}°C" if report.temperatures.cpu_package_temp else "N/A"
    mem = report.memory
    counts = report.docker.counts
    lines = [
        f"CPU: {report.cpu.usage_perc:.1f}% | Load: {report.load.load_1m:.2f} | Temp: {temp}",
        f"RAM: {mem.ram_used_perc:.1f}% ({_gib(mem.ram_used)} / {_gib(mem.ram_total)}) | Swap: {mem.swap_used_perc:.1f}%",
        f"Containers: {counts.running} running / {counts.total} total (unhealthy: {counts.unhealthy})",
    ]
    if root := report.root_disk:
        lines.append(f"Root disk: {root.used_perc:.1f}% used ({_gib(root.avail)} free)")
    updates = report.updates
    if updates.total_updates:
        lines.append(f"Updates: {updates.total_updates} upgradable ({updates.security_updates} security)")
    return lines


def _header(report: HealthReport) -> str:
    return f"{ICONS[report.overall_status]} {report.hostname}: {report.overall_status} ({report.timestamp})"


def _bullets(title: str, items: list[str]) -> list[str]:
    return ["", f"{title}:", *(f"• {item}" for item in items)] if items else []


def summary_message(report: HealthReport) -> str:
    """Message for OK and WARNING runs."""
    return "\n".join([_header(report), *_vitals(report), *_bullets("Warnings", report.warnings)])


def critical_message(report: HealthReport, diagnosis: Diagnosis | None, diagnosis_error: str | None = None) -> str:
    lines = [_header(report), *_bullets("Critical", report.criticals), *_bullets("Warnings", report.warnings)]
    if diagnosis:
        lines += ["", f"🔎 Diagnosis: {diagnosis.headline}"]
        for i, p in enumerate(diagnosis.problems, 1):
            lines += ["", f"{i}. {p.issue}", f"Cause: {p.likely_cause}", f"Fix: {p.suggested_fix}"]
    elif diagnosis_error:
        lines += ["", f"(LLM diagnosis failed: {diagnosis_error[:300]})"]
    lines += ["", *_vitals(report)]
    return "\n".join(lines)


def error_message(error: BaseException) -> str:
    return f"❌ Server agent run failed: {type(error).__name__}: {str(error)[:1000]}"
