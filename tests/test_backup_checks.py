"""Tests for the backup checks in bin/server-health.

The health script is a standalone CLI with no .py suffix, so it is loaded from
its path rather than imported. These cover the failure paths specifically: the
check previously reported "Unknown" for months while the backups themselves were
fine, so a healthy-path-only test would not have caught the fault.
"""

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "server-health"


def _load():
    spec = importlib.util.spec_from_loader(
        "server_health_cli",
        importlib.machinery.SourceFileLoader("server_health_cli", str(SCRIPT)),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sh = _load()


def _stamp(hours_ago: float) -> datetime:
    return datetime.now() - timedelta(hours=hours_ago)


def _mc_line(instance: str, when: datetime, warned: bool = False) -> str:
    name = f"{instance}_backup_{when:%Y-%m-%d_%H%M}.tar.gz"
    if warned:
        return f"Backup successful (with warnings: files changed during read): {name}"
    return f"Backup successful: {name}"


def _write_mc(tmp_path, monkeypatch, lines, *, create_archives=True, live=("survival",)):
    log = tmp_path / "backup_log.log"
    log.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(sh, "MC_BACKUP_LOG", str(log))

    if create_archives:
        for line in lines:
            if ".tar.gz" in line:
                (tmp_path / line.split(": ")[-1].strip()).write_text("archive")

    script = tmp_path / "mc_backup.sh"
    entries = "\n".join(f'    "{name}:id{i}"' for i, name in enumerate(live))
    script.write_text(f"INSTANCES=(\n{entries}\n)\n")
    monkeypatch.setattr(sh, "MC_BACKUP_SCRIPT", str(script))
    return log


# --- _tail_text ------------------------------------------------------------

def test_tail_text_reads_a_small_file(tmp_path):
    """Regression: seeking to EOF without seeking back returned an empty string,
    so every check reading a file under the window size silently found nothing."""
    path = tmp_path / "small.log"
    path.write_text("one\ntwo\n")
    assert sh._tail_text(str(path)) == "one\ntwo\n"


def test_tail_text_truncates_a_big_file(tmp_path):
    path = tmp_path / "big.log"
    path.write_text("x" * 5000 + "TAIL")
    text = sh._tail_text(str(path), max_bytes=100)
    assert text.endswith("TAIL")
    assert len(text) == 100


# --- cadence inference -----------------------------------------------------

def test_median_interval_needs_three_points():
    assert sh._median_interval_hours([_stamp(10), _stamp(5)]) is None


def test_median_interval_detects_a_daily_cadence():
    times = sorted(_stamp(24 * i) for i in range(6))
    assert sh._median_interval_hours(times) == pytest.approx(24, abs=0.1)


def test_median_interval_ignores_one_long_gap():
    times = sorted([_stamp(500), _stamp(72), _stamp(48), _stamp(24), _stamp(0)])
    assert sh._median_interval_hours(times) == pytest.approx(24, abs=0.1)


# --- Minecraft backups -----------------------------------------------------

def test_mc_backup_healthy(tmp_path, monkeypatch):
    _write_mc(tmp_path, monkeypatch, [_mc_line("survival", _stamp(3))])
    result = sh._get_mc_backup()
    assert result["ok"] is True
    assert result["age_hours"] == pytest.approx(3, abs=0.2)


def test_mc_backup_stale_is_not_ok(tmp_path, monkeypatch):
    _write_mc(tmp_path, monkeypatch, [_mc_line("survival", _stamp(80))])
    result = sh._get_mc_backup()
    assert result["ok"] is False
    assert "80h old" in result["detail"]


def test_mc_backup_with_warnings_is_not_ok(tmp_path, monkeypatch):
    _write_mc(tmp_path, monkeypatch, [_mc_line("survival", _stamp(2), warned=True)])
    result = sh._get_mc_backup()
    assert result["ok"] is False
    assert result["archives"][0]["warnings"] is True


def test_mc_backup_missing_archive_is_not_ok(tmp_path, monkeypatch):
    """Logged as successful but absent from disk: a pruned or deleted archive."""
    _write_mc(tmp_path, monkeypatch, [_mc_line("survival", _stamp(2))], create_archives=False)
    result = sh._get_mc_backup()
    assert result["ok"] is False
    assert "missing from disk" in result["detail"]


def test_mc_backup_missing_log_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "MC_BACKUP_LOG", str(tmp_path / "absent.log"))
    result = sh._get_mc_backup()
    assert result["ok"] is False
    assert "No backup log" in result["detail"]


def test_mc_backup_ignores_retired_instances(tmp_path, monkeypatch):
    """A retired instance keeps its final archive in the log for ever, which
    would otherwise read as a permanently stale backup."""
    _write_mc(
        tmp_path,
        monkeypatch,
        [_mc_line("oneblock", _stamp(400)), _mc_line("survival", _stamp(2))],
        live=("survival",),
    )
    result = sh._get_mc_backup()
    assert result["ok"] is True
    assert result["retired_instances"] == ["oneblock"]


def test_mc_backup_flags_a_live_instance_with_no_backup(tmp_path, monkeypatch):
    _write_mc(
        tmp_path,
        monkeypatch,
        [_mc_line("survival", _stamp(2))],
        live=("survival", "reuserver"),
    )
    result = sh._get_mc_backup()
    assert result["ok"] is False
    assert "reuserver" in result["detail"]


# --- Kopia second-drive jobs ----------------------------------------------

def _write_kopia_log(tmp_path, monkeypatch, entries):
    log = tmp_path / "kopia_backup2.log"
    lines = []
    for job, when in entries:
        lines.append(f"=== {when.isoformat()} {job} start")
        lines.append("Copying...")
        lines.append(f"=== {when.isoformat()} {job} done")
    log.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(sh, "KOPIA2_LOG", str(log))


def test_kopia_jobs_fresh_mirror_is_ok(tmp_path, monkeypatch):
    _write_kopia_log(tmp_path, monkeypatch, [("mirror", _stamp(4))])
    jobs = sh._get_kopia_jobs()
    assert jobs["mirror"]["ok"] is True


def test_kopia_jobs_stale_mirror_is_not_ok(tmp_path, monkeypatch):
    _write_kopia_log(tmp_path, monkeypatch, [("mirror", _stamp(72))])
    jobs = sh._get_kopia_jobs()
    assert jobs["mirror"]["ok"] is False


def test_kopia_jobs_weekly_media_tolerates_days(tmp_path, monkeypatch):
    _write_kopia_log(tmp_path, monkeypatch, [("media", _stamp(120))])
    jobs = sh._get_kopia_jobs()
    assert jobs["media"]["ok"] is True


def test_kopia_jobs_takes_the_newest_run(tmp_path, monkeypatch):
    _write_kopia_log(
        tmp_path, monkeypatch, [("mirror", _stamp(300)), ("mirror", _stamp(5))]
    )
    assert sh._get_kopia_jobs()["mirror"]["age_hours"] == pytest.approx(5, abs=0.2)


def test_kopia_jobs_finds_a_weekly_run_buried_by_later_output(tmp_path, monkeypatch):
    """Regression: only the last 128 KB was read, so by midweek the nightly
    mirror output had pushed Sunday's media marker out of view and a good backup
    was reported as having no completed run."""
    media, mirror = _stamp(76), _stamp(2)
    log = tmp_path / "kopia_backup2.log"
    log.write_text(
        f"=== {media.isoformat()} media done\n"
        f"=== {mirror.isoformat()} mirror start\n"
        + "\r  Copied 1 blobs (132 KB)" * 20000
        + f"\n=== {mirror.isoformat()} mirror done\n"
    )
    monkeypatch.setattr(sh, "KOPIA2_LOG", str(log))
    jobs = sh._get_kopia_jobs()
    assert jobs["media"]["ok"] is True
    assert jobs["mirror"]["ok"] is True


def test_kopia_jobs_ignores_a_run_that_only_started(tmp_path, monkeypatch):
    log = tmp_path / "kopia_backup2.log"
    log.write_text(f"=== {_stamp(2).isoformat()} mirror start\n")
    monkeypatch.setattr(sh, "KOPIA2_LOG", str(log))
    assert sh._get_kopia_jobs() == {}


# --- Kopia repository sources ---------------------------------------------

def _fake_kopia(monkeypatch, snapshots, returncode=0, stderr=""):
    import json as _json
    import subprocess

    class Result:
        def __init__(self):
            self.returncode = returncode
            self.stdout = _json.dumps(snapshots)
            self.stderr = stderr

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Result())
    monkeypatch.setattr(sh.subprocess, "run", lambda *a, **k: Result())


def _snap(path, when):
    return {"source": {"path": path}, "startTime": when.isoformat()}


def test_kopia_sources_daily_source_is_ok(monkeypatch):
    snaps = [_snap("/data/home", _stamp(24 * i)) for i in range(6)]
    _fake_kopia(monkeypatch, snaps)
    result = sh._get_kopia_sources()
    assert result["available"] is True
    source = result["sources"][0]
    assert source["ok"] is True
    assert source["expected_interval_hours"] == pytest.approx(24, abs=0.5)


def test_kopia_sources_weekly_source_not_stale_after_two_days(monkeypatch):
    """A weekly source two days old is healthy; a fixed daily threshold for every
    source reported it as stale."""
    snaps = [_snap("/data/root", _stamp(168 * i + 48)) for i in range(5)]
    _fake_kopia(monkeypatch, snaps)
    source = sh._get_kopia_sources()["sources"][0]
    assert source["expected_interval_hours"] == pytest.approx(168, abs=1)
    assert source["ok"] is True


def test_kopia_sources_daily_source_gone_quiet_is_flagged(monkeypatch):
    snaps = [_snap("/data/home", _stamp(24 * i + 200)) for i in range(6)]
    _fake_kopia(monkeypatch, snaps)
    source = sh._get_kopia_sources()["sources"][0]
    assert source["ok"] is False


def test_kopia_sources_one_off_import_never_alerts(monkeypatch):
    """A single stray source would otherwise warn every day for ever, and a
    check that nags gets switched off."""
    _fake_kopia(monkeypatch, [_snap("/data/tp", _stamp(3600))])
    source = sh._get_kopia_sources()["sources"][0]
    assert source["scheduled"] is False
    assert source["ok"] is True


def test_kopia_sources_reports_a_failed_command(monkeypatch):
    _fake_kopia(monkeypatch, [], returncode=1, stderr="Error: repository not connected")
    result = sh._get_kopia_sources()
    assert result["available"] is False
    assert "not connected" in result["error"]
