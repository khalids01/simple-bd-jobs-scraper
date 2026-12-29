import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from bd_job_scraper import settings as scraper_settings
from bd_job_scraper import scraper
from bd_job_scraper.main import app, fetch_on_start


def test_health_returns_ok():
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_fetch_on_start_config_parses_booleans(monkeypatch, tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"fetchOnStart": False}), encoding="utf-8")
    monkeypatch.setattr(scraper_settings, "CONFIG_PATH", config_file)

    assert scraper_settings.get_settings().fetch_on_start is False

    config_file.write_text(json.dumps({"fetchOnStart": True}), encoding="utf-8")
    assert scraper_settings.get_settings().fetch_on_start is True


def test_fetch_on_start_config_defaults_invalid_values(monkeypatch, tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"fetchOnStart": "true"}), encoding="utf-8")
    monkeypatch.setattr(scraper_settings, "CONFIG_PATH", config_file)

    assert scraper_settings.get_settings().fetch_on_start is True


def test_fetch_on_start_runs_when_enabled(monkeypatch):
    calls = []

    async def fake_refresh_cache(*args, **kwargs):
        calls.append(kwargs)
        return scraper.JobsResponse(
            jobs=[scraper.BdJob(job_id="new-1", title="New Job")],
            fetched=1,
            requested_limit=20,
            pages_requested=4,
            total_records_found=1,
            total_pages=1,
        )

    monkeypatch.setattr("bd_job_scraper.main.refresh_cache", fake_refresh_cache)

    settings = scraper.Settings(
        request_delay_seconds=0,
        request_timeout_seconds=20,
        refresh_interval_seconds=21600,
        default_limit=20,
        default_pages=4,
        default_rpp=50,
        fetch_on_start=True,
    )

    asyncio.run(fetch_on_start(settings))

    assert calls == [
        {
            "limit": 20,
            "start_page": 1,
            "pages": 4,
            "rpp": 50,
        }
    ]


def test_fetch_on_start_skips_when_disabled(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    calls = []

    async def fake_refresh_cache(*args, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("bd_job_scraper.main.refresh_cache", fake_refresh_cache)

    settings = scraper.Settings(
        request_delay_seconds=0,
        request_timeout_seconds=20,
        refresh_interval_seconds=21600,
        default_limit=20,
        default_pages=4,
        default_rpp=50,
        fetch_on_start=False,
    )

    asyncio.run(fetch_on_start(settings))

    assert calls == []
    assert "fetchOnStart disabled" in caplog.text


def test_fetch_on_start_failure_does_not_raise(monkeypatch, caplog):
    caplog.set_level(logging.ERROR)

    async def fake_refresh_cache(*args, **kwargs):
        raise scraper.BdJobsScraperError("network failed")

    monkeypatch.setattr("bd_job_scraper.main.refresh_cache", fake_refresh_cache)

    settings = scraper.Settings(
        request_delay_seconds=0,
        request_timeout_seconds=20,
        refresh_interval_seconds=21600,
        default_limit=20,
        default_pages=4,
        default_rpp=50,
        fetch_on_start=True,
    )

    asyncio.run(fetch_on_start(settings))

    assert "fetchOnStart failed; scraper will retry on /jobs" in caplog.text


def test_jobs_returns_cached_db_immediately(monkeypatch, tmp_path):
    db_file = tmp_path / "db.json"
    db_file.write_text(
        json.dumps(
            {
                "last_fetch_time": "2026-07-05T10:00:00Z",
                "next_fetch_time": "2999-01-01T00:00:00Z",
                "jobs": [
                    {"job_id": "expired", "title": "Expired", "deadline_at": "2000-01-01", "is_verified": True, "is_online": True},
                    {"job_id": "unverified", "title": "Unverified", "deadline_at": "2999-01-01", "is_online": True},
                    {"job_id": "malformed"},
                    {
                        "job_id": "cached-1",
                        "title": "Cached Job",
                        "company_name": "Cached Company",
                        "deadline_at": "2999-01-01",
                        "is_verified": True,
                        "is_online": True,
                    }
                ],
                "total_records_found": 1,
                "total_pages": 1,
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(scraper, "DB_PATH", db_file)

    client = TestClient(app)
    response = client.get("/jobs?limit=1")

    assert response.status_code == 200
    body = response.json()
    assert body["fetched"] == 1
    assert body["jobs"][0]["job_id"] == "cached-1"


def test_jobs_refreshes_due_cache_after_response(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    db_file = tmp_path / "db.json"
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    db_file.write_text(
        json.dumps(
            {
                "last_fetch_time": yesterday,
                "next_fetch_time": yesterday,
                "jobs": [{"job_id": "old-1", "title": "Old Job", "deadline_at": "2999-01-01", "is_verified": True, "is_online": True}],
                "total_records_found": 1,
                "total_pages": 1,
                "source": "old",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(scraper, "DB_PATH", db_file)

    async def fake_fetch_jobs(*args, **kwargs):
        return scraper.JobsResponse(
            jobs=[scraper.BdJob(job_id="new-1", title="New Job")],
            fetched=1,
            requested_limit=10,
            pages_requested=1,
            total_records_found=1,
            total_pages=1,
        )

    monkeypatch.setattr(scraper, "fetch_jobs", fake_fetch_jobs)

    client = TestClient(app)
    response = client.get("/jobs?limit=10&pages=1")

    assert response.status_code == 200
    body = response.json()
    assert body["jobs"][0]["job_id"] == "old-1"

    stored = json.loads(db_file.read_text(encoding="utf-8"))
    assert stored["jobs"][0]["job_id"] == "new-1"
    assert stored["last_fetch_time"]
    assert stored["next_fetch_time"]
    assert "send 1 new jobs by api" in caplog.text
    assert "fetched 1 new jobs" in caplog.text


def future_deadline(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


def detail_fixture(**overrides):
    description = (
        "Lead project planning, coordinate stakeholders, manage delivery risks, "
        "prepare reports, and keep execution aligned with business goals."
    )
    base = {
        "JobId": "1506788",
        "JobFound": "True",
        "error": "0",
        "Closed": 0,
        "OnlineJob": True,
        "Verified": True,
        "JobTitle": "Project Manager",
        "CompnayName": "DhakaTech",
        "PostedOn": "Jul 8, 2026",
        "Deadline": "Aug 7, 2026",
        "DeadlineDB": future_deadline(),
        "JobLocation": "Dhaka",
        "JobWorkPlace": "Work at office",
        "JobNature": "Full Time",
        "JobDescription": f"<p>{description}</p>",
        "EducationRequirements": "<p>Bachelor degree</p>",
        "experience": "<ul><li>At least 5 years</li></ul>",
        "JobOtherBenifits": "<ul><li>Festival Bonus: 2</li></ul>",
        "SkillsRequired": "Leadership, Planning",
        "SuggestedSkills": "Reporting",
        "JobSalaryRange": "Negotiable",
        "JobSalaryRangeText": "Negotiable",
        "JobSalaryMinSalary": "0",
        "JobSalaryMaxSalary": "0",
        "JobLOgoName": "https://example.com/logo.png",
    }
    return {**base, **overrides}


def test_normalize_detail_job_keeps_only_verified_public_jobs():
    job = scraper.normalize_detail_job(
        detail_fixture(),
        {"Jobid": "1506788", "isEarlyAccess": False},
    )

    assert job is not None
    assert job.job_id == "1506788"
    assert job.location == "Dhaka"
    assert job.workplace == "Work at office"
    assert job.salary_range == "Negotiable"
    assert job.salary_min is None
    assert job.salary_max is None
    assert job.skills == ["Leadership", "Planning", "Reporting"]
    assert job.apply_url == "https://bdjobs.com/h/details/1506788?ln=1"
    assert "jobdetails.asp" not in job.source_url


@pytest.mark.parametrize(
    "overrides",
    [
        {"Closed": 1},
        {"OnlineJob": False},
        {"JobLocation": ""},
        {"JobWorkPlace": ""},
        {"JobDescription": "<p>Too short</p>"},
        {"DeadlineDB": "2020-01-01"},
    ],
)
def test_normalize_detail_job_skips_bad_jobs(overrides):
    assert scraper.normalize_detail_job(detail_fixture(**overrides)) is None


def test_list_candidates_skip_early_access_and_offline_jobs():
    candidates = scraper.list_candidates_from_page(
        {
            "data": [
                {"Jobid": "early", "isEarlyAccess": True, "OnlineJob": True},
                {"Jobid": "offline", "isEarlyAccess": False, "OnlineJob": False},
                {"Jobid": "public", "isEarlyAccess": False, "OnlineJob": True},
            ]
        }
    )

    assert [candidate["Jobid"] for candidate in candidates] == ["public"]


def test_fetch_jobs_verifies_detail_before_returning(monkeypatch):
    async def fake_fetch_list_page(client, page, rpp):
        return {
            "common": {"total_records_found": 2, "totalpages": 1},
            "data": [
                {"Jobid": "early", "isEarlyAccess": True, "OnlineJob": True},
                {"Jobid": "good", "isEarlyAccess": False, "OnlineJob": True},
            ],
        }

    async def fake_fetch_detail_job(client, job_id):
        if job_id == "good":
            return detail_fixture(JobId="good")
        return None

    monkeypatch.setattr(scraper, "fetch_list_page", fake_fetch_list_page)
    monkeypatch.setattr(scraper, "fetch_detail_job", fake_fetch_detail_job)

    settings = scraper.Settings(
        request_delay_seconds=0,
        request_timeout_seconds=20,
        refresh_interval_seconds=21600,
        default_limit=20,
        default_pages=4,
        default_rpp=50,
    )

    response = asyncio.run(
        scraper.fetch_jobs(settings, limit=1, start_page=1, pages=1, rpp=50)
    )

    assert response.fetched == 1
    assert response.jobs[0].job_id == "good"


def test_expired_cache_fetch_failure_does_not_return_demo_json(monkeypatch, tmp_path):
    db_file = tmp_path / "db.json"
    db_file.write_text(
        json.dumps({"jobs": [{"job_id": "expired", "title": "Expired", "deadline_at": "2000-01-01", "is_verified": True, "is_online": True}], "total_records_found": 1}),
        encoding="utf-8",
    )
    monkeypatch.setattr(scraper, "DB_PATH", db_file)

    async def fake_fetch_jobs(*args, **kwargs):
        raise scraper.BdJobsScraperError("network failed")

    monkeypatch.setattr(scraper, "fetch_jobs", fake_fetch_jobs)

    client = TestClient(app)
    response = client.get("/jobs?limit=10")

    assert response.status_code == 503
    assert "network failed" in response.json()["detail"]
