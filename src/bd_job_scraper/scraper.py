import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from .models import BdJob, JobsResponse
from .settings import Settings

LIST_API_URL = (
    "https://gateway.bdjobs.com/recruitment-account-test/api/JobSearch/GetJobSearch"
)
PUBLIC_JOB_URL = "https://www.bdjobs.com/jobdetails.asp?id={job_id}"
DEMO_DATA_PATH = Path(__file__).resolve().parents[2] / "bd-jobs.json"
DB_PATH = Path(__file__).resolve().parents[2] / "db.json"
_refresh_lock = asyncio.Lock()


class BdJobsScraperError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def next_fetch_time(settings: Settings) -> str:
    next_time = utc_now().timestamp() + settings.refresh_interval_seconds
    return datetime.fromtimestamp(next_time, timezone.utc).isoformat().replace(
        "+00:00",
        "Z",
    )


def strip_html(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text.strip():
        return None
    clean = BeautifulSoup(text, "html.parser").get_text(separator=" ", strip=True)
    return clean or None


def integer_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def source_url(job_id: str) -> str:
    return PUBLIC_JOB_URL.format(job_id=job_id)


def normalize_list_job(raw: dict[str, Any]) -> BdJob | None:
    job_id = str(raw.get("Jobid") or raw.get("JobId") or "").strip()
    title = str(raw.get("jobTitle") or raw.get("JobTitle") or "").strip()
    if not job_id or not title:
        return None

    salary = raw.get("Salary") if isinstance(raw.get("Salary"), dict) else {}
    apply_url = raw.get("ApplyURL") or raw.get("applyUrl") or source_url(job_id)

    return BdJob(
        job_id=job_id,
        title=title,
        company_name=raw.get("companyName") or raw.get("CompnayName"),
        posted_at=raw.get("publishDate") or raw.get("PostedOn"),
        deadline=raw.get("deadline") or raw.get("Deadline"),
        deadline_at=raw.get("deadlineDB"),
        vacancies=raw.get("Vacancies") or raw.get("JobVacancies"),
        job_description=strip_html(raw.get("jobDescription") or raw.get("JobDescription")),
        education_requirements=strip_html(raw.get("eduRec") or raw.get("EducationRequirements")),
        experience=strip_html(raw.get("experience")),
        location=raw.get("location") or raw.get("JobLocation"),
        job_nature=raw.get("JobType") or raw.get("JobNature"),
        workplace=raw.get("WorkPlace") or raw.get("JobWorkPlace"),
        category_id=raw.get("Cat_id"),
        salary_range=salary.get("SalaryRange") or raw.get("JobSalaryRange"),
        salary_min=integer_or_none(salary.get("MinSalary") or raw.get("JobSalaryMinSalary")),
        salary_max=integer_or_none(salary.get("MaxSalary") or raw.get("JobSalaryMaxSalary")),
        salary_type=salary.get("SalaryType"),
        salary_negotiable=salary.get("IsNegotiable"),
        company_logo=raw.get("logoUrl") or raw.get("JobLOgoName"),
        apply_url=apply_url,
        source_url=source_url(job_id),
        raw=raw,
    )


async def fetch_list_page(
    client: httpx.AsyncClient,
    page: int,
    rpp: int,
) -> dict[str, Any]:
    response = await client.get(
        LIST_API_URL,
        params={"isPro": 1, "rpp": rpp, "pg": page},
    )
    if response.status_code != 200:
        raise BdJobsScraperError(f"BDJobs list API returned {response.status_code}")

    data = response.json()
    if data.get("statuscode") != "1":
        raise BdJobsScraperError(data.get("message") or "BDJobs list API failed")
    return data


def jobs_from_page(page_data: dict[str, Any]) -> list[BdJob]:
    raw_jobs = [
        *page_data.get("data", []),
        *page_data.get("premiumData", []),
    ]
    normalized = [normalize_list_job(job) for job in raw_jobs]
    return [job for job in normalized if job is not None]


def fetch_demo_jobs(limit: int, pages: int) -> JobsResponse:
    if not DEMO_DATA_PATH.exists():
        raise BdJobsScraperError(f"Demo data file not found: {DEMO_DATA_PATH}")

    with DEMO_DATA_PATH.open(encoding="utf-8") as file:
        data = json.load(file)

    raw_jobs = data.get("jobs", []) if isinstance(data, dict) else data
    if not isinstance(raw_jobs, list):
        raise BdJobsScraperError("Demo data must be an array or { jobs: [...] }")

    jobs = [BdJob.model_validate(job) for job in raw_jobs[:limit]]
    return JobsResponse(
        jobs=jobs,
        fetched=len(jobs),
        requested_limit=limit,
        pages_requested=pages,
        total_records_found=len(raw_jobs),
        total_pages=1,
    )


def load_demo_data() -> dict[str, Any]:
    response = fetch_demo_jobs(limit=500, pages=1)
    return {
        "last_fetch_time": None,
        "next_fetch_time": None,
        "jobs": [job.model_dump(mode="json") for job in response.jobs],
        "total_records_found": response.total_records_found,
        "total_pages": response.total_pages,
        "source": "demo",
    }


def load_db() -> dict[str, Any]:
    if not DB_PATH.exists():
        return load_demo_data()

    try:
        with DB_PATH.open(encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError):
        return load_demo_data()

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("jobs"), list)
        or len(data.get("jobs", [])) == 0
    ):
        return load_demo_data()

    return data


def write_db(data: dict[str, Any]) -> None:
    tmp_path = DB_PATH.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    tmp_path.replace(DB_PATH)


def get_cached_jobs(*, limit: int, pages: int) -> JobsResponse:
    data = load_db()
    raw_jobs = data.get("jobs", [])
    jobs = [BdJob.model_validate(job) for job in raw_jobs[:limit]]
    return JobsResponse(
        jobs=jobs,
        fetched=len(jobs),
        requested_limit=limit,
        pages_requested=pages,
        total_records_found=data.get("total_records_found") or len(raw_jobs),
        total_pages=data.get("total_pages"),
    )


def is_refresh_due(data: dict[str, Any]) -> bool:
    next_fetch = parse_iso(data.get("next_fetch_time"))
    return next_fetch is None or next_fetch <= utc_now()


async def fetch_jobs(
    settings: Settings,
    *,
    limit: int,
    start_page: int,
    pages: int,
    rpp: int,
) -> JobsResponse:
    jobs: list[BdJob] = []
    total_records_found: int | None = None
    total_pages: int | None = None

    headers = {
        "User-Agent": "reel-recruits-bd-job-scraper/0.1 (+internal importer)",
        "Accept": "application/json",
    }

    try:
        async with httpx.AsyncClient(
            timeout=settings.request_timeout_seconds,
            headers=headers,
        ) as client:
            for index, page in enumerate(range(start_page, start_page + pages)):
                if index > 0 and settings.request_delay_seconds > 0:
                    await asyncio.sleep(settings.request_delay_seconds)

                page_data = await fetch_list_page(client, page, rpp)
                common = page_data.get("common") or {}
                total_records_found = total_records_found or common.get(
                    "total_records_found"
                )
                total_pages = total_pages or common.get("totalpages")

                jobs.extend(jobs_from_page(page_data))
                if len(jobs) >= limit:
                    break
    except (BdJobsScraperError, httpx.HTTPError, ValueError, json.JSONDecodeError):
        return fetch_demo_jobs(limit, pages)

    return JobsResponse(
        jobs=jobs[:limit],
        fetched=min(len(jobs), limit),
        requested_limit=limit,
        pages_requested=pages,
        total_records_found=total_records_found,
        total_pages=total_pages,
    )


async def refresh_cache_if_due(
    settings: Settings,
    *,
    limit: int,
    start_page: int,
    pages: int,
    rpp: int,
) -> None:
    if _refresh_lock.locked():
        return

    async with _refresh_lock:
        current_data = load_db()
        if not is_refresh_due(current_data):
            return

        response = await fetch_jobs(
            settings,
            limit=limit,
            start_page=start_page,
            pages=pages,
            rpp=rpp,
        )

        write_db(
            {
                "last_fetch_time": iso_now(),
                "next_fetch_time": next_fetch_time(settings),
                "jobs": [job.model_dump(mode="json") for job in response.jobs],
                "total_records_found": response.total_records_found,
                "total_pages": response.total_pages,
                "source": "refreshed",
            }
        )
