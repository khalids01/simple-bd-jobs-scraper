import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from bd_job_scraper import scraper
from bd_job_scraper.main import app


def test_health_returns_ok():
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_jobs_returns_cached_db_immediately(monkeypatch, tmp_path):
    db_file = tmp_path / "db.json"
    demo_file = tmp_path / "bd-jobs.json"
    db_file.write_text(
        json.dumps(
            {
                "last_fetch_time": "2026-07-05T10:00:00Z",
                "next_fetch_time": "2999-01-01T00:00:00Z",
                "jobs": [
                    {
                        "job_id": "cached-1",
                        "title": "Cached Job",
                        "company_name": "Cached Company",
                    }
                ],
                "total_records_found": 1,
                "total_pages": 1,
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    demo_file.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    monkeypatch.setattr(scraper, "DB_PATH", db_file)
    monkeypatch.setattr(scraper, "DEMO_DATA_PATH", demo_file)

    client = TestClient(app)
    response = client.get("/jobs?limit=10")

    assert response.status_code == 200
    body = response.json()
    assert body["fetched"] == 1
    assert body["jobs"][0]["job_id"] == "cached-1"


def test_jobs_refreshes_due_cache_after_response(monkeypatch, tmp_path):
    db_file = tmp_path / "db.json"
    demo_file = tmp_path / "bd-jobs.json"
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    db_file.write_text(
        json.dumps(
            {
                "last_fetch_time": yesterday,
                "next_fetch_time": yesterday,
                "jobs": [{"job_id": "old-1", "title": "Old Job"}],
                "total_records_found": 1,
                "total_pages": 1,
                "source": "old",
            }
        ),
        encoding="utf-8",
    )
    demo_file.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    monkeypatch.setattr(scraper, "DB_PATH", db_file)
    monkeypatch.setattr(scraper, "DEMO_DATA_PATH", demo_file)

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


def test_empty_db_uses_demo_json_immediately(monkeypatch, tmp_path):
    db_file = tmp_path / "db.json"
    demo_file = tmp_path / "bd-jobs.json"
    db_file.write_text(
        json.dumps({"jobs": [], "total_records_found": 0}),
        encoding="utf-8",
    )
    demo_file.write_text(
        json.dumps({"jobs": [{"job_id": "demo-1", "title": "Demo Job"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(scraper, "DB_PATH", db_file)
    monkeypatch.setattr(scraper, "DEMO_DATA_PATH", demo_file)

    client = TestClient(app)
    response = client.get("/jobs?limit=10")

    assert response.status_code == 200
    body = response.json()
    assert body["jobs"][0]["job_id"] == "demo-1"
