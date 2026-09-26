import json
from pathlib import Path

import httpx
import pytest

from server_agent import __main__ as agent
from server_agent import health, llm, messages
from server_agent.models import Diagnosis, HealthReport, Problem
from server_agent import telegram
from server_agent.telegram import split_message

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "ok.json").read_text())


def make_report(status="OK", criticals=(), warnings=(), unhealthy=()) -> dict:
    data = json.loads(json.dumps(FIXTURE))
    data.update(overall_status=status, criticals=list(criticals), warnings=list(warnings))
    for c in data["docker"]["containers"]:
        if c["name"] in unhealthy:
            c["health"] = "unhealthy"
    return data


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    return agent.Settings(_env_file=None)


def stub_health(monkeypatch, data: dict):
    raw = json.dumps(data)
    monkeypatch.setattr(health, "get_health_report", lambda cmd: (HealthReport.model_validate_json(raw), raw))
    monkeypatch.setattr(health, "get_full_report", lambda cmd: "full report")
    monkeypatch.setattr(health, "gather_context", lambda report: {})


def test_parses_real_output():
    report = HealthReport.model_validate(FIXTURE)
    assert report.docker.counts.total > 0
    assert report.root_disk is not None


def test_ok_does_not_call_llm(monkeypatch, settings):
    stub_health(monkeypatch, make_report("OK"))
    monkeypatch.setattr(llm, "diagnose", lambda *a: pytest.fail("LLM called"))
    text = agent.build_message(settings)
    assert text.startswith("✅")


def test_warning_lists_warnings_without_llm(monkeypatch, settings):
    stub_health(monkeypatch, make_report("WARNING", warnings=["System restart required"]))
    monkeypatch.setattr(llm, "diagnose", lambda *a: pytest.fail("LLM called"))
    text = agent.build_message(settings)
    assert "• System restart required" in text


def test_critical_includes_diagnosis(monkeypatch, settings):
    stub_health(monkeypatch, make_report("CRITICAL", criticals=["Backup drive not mounted"]))
    diagnosis = Diagnosis(headline="Backup disk missing", problems=[Problem(issue="a", likely_cause="b", suggested_fix="c")])
    monkeypatch.setattr(llm, "diagnose", lambda *a: diagnosis)
    text = agent.build_message(settings)
    assert "🚨" in text and "Backup drive not mounted" in text and "Backup disk missing" in text and "Fix: c" in text


def test_critical_still_reports_when_llm_fails(monkeypatch, settings):
    stub_health(monkeypatch, make_report("CRITICAL", criticals=["Backup drive not mounted"]))

    def boom(*a):
        raise RuntimeError("OpenRouter returned 402")

    monkeypatch.setattr(llm, "diagnose", boom)
    text = agent.build_message(settings)
    assert "Backup drive not mounted" in text and "LLM diagnosis failed" in text


def test_critical_still_reports_when_full_report_times_out(monkeypatch, settings):
    stub_health(monkeypatch, make_report("CRITICAL", criticals=["Backup drive not mounted"]))

    def timeout(cmd):
        raise health.subprocess.TimeoutExpired(cmd, 120)

    monkeypatch.setattr(health, "get_full_report", timeout)
    text = agent.build_message(settings)
    assert "Backup drive not mounted" in text and "LLM diagnosis failed" in text


def test_telegram_error_hides_token(monkeypatch):
    request = httpx.Request("POST", "https://api.telegram.org/botSECRET/sendMessage")
    monkeypatch.setattr(telegram.httpx, "post", lambda *a, **k: httpx.Response(400, text="chat not found", request=request))
    with pytest.raises(RuntimeError) as e:
        telegram.send_message("SECRET", "1", "hi")
    assert "SECRET" not in str(e.value) and "chat not found" in str(e.value)


def test_invalid_json_raises():
    with pytest.raises(ValueError):
        HealthReport.model_validate_json('{"overall_status": "BROKEN"}')


def test_unhealthy_containers():
    report = HealthReport.model_validate(make_report(unhealthy=[FIXTURE["docker"]["containers"][0]["name"]]))
    assert report.unhealthy_containers == [FIXTURE["docker"]["containers"][0]["name"]]


def test_strict_schema_requires_all_fields():
    schema = llm._response_format(Diagnosis)["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert set(schema["$defs"]["Problem"]["required"]) == {"issue", "likely_cause", "suggested_fix"}


def test_split_message():
    text = "\n".join(["x" * 100] * 100)
    chunks = split_message(text, limit=1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_error_message():
    assert "ValueError: bad" in messages.error_message(ValueError("bad"))
