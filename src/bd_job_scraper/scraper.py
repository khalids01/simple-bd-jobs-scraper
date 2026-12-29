import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup
from pydantic import ValidationError

from .models import BdJob, JobsResponse
from .settings import Settings

LIST_API_URL = (
    "https://gateway.bdjobs.com/recruitment-account-test/api/JobSearch/GetJobSearch"
)
DETAIL_API_URL = "https://gateway.bdjobs.com/jobapply/api/JobSubsystem/Job-Details"
PUBLIC_JOB_URL = "https://bdjobs.com/h/details/{job_id}?ln=1"
DB_PATH = Path(
    os.environ.get("BDJOBS_CACHE_PATH")
    or Path(__file__).resolve().parents[2] / "db.json"
)
BANGLADESH_TIME = timezone(timedelta(hours=6))
MIN_DESCRIPTION_CHARS = 80
_refresh_lock = asyncio.Lock()
logger = logging.getLogger(__name__)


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


def text_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def boolean_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    return None


def split_csv(value: Any) -> list[str]:
    if value is None:
        return []
    return [
        item.strip()
        for item in str(value).split(",")
        if item and item.strip()
    ]


def parse_deadline(value: str | None) -> datetime | None:
    if not value:
        return None

    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    return None


def deadline_is_valid(value: str | None) -> bool:
    parsed = parse_deadline(value)
    if parsed is None:
        return False
    return parsed.date() >= utc_now().astimezone(BANGLADESH_TIME).date()


def source_url(job_id: str) -> str:
    return PUBLIC_JOB_URL.format(job_id=job_id)


def salary_period(value: str | None) -> str | None:
    normalized = value.lower() if value else ""
    if "month" in normalized:
        return "Monthly"
    if "year" in normalized:
        return "Yearly"
    if "day" in normalized:
        return "Daily"
    if "hour" in normalized:
        return "Hourly"
    return None


def salary_range_from_detail(raw: dict[str, Any]) -> str | None:
    salary_text = text_or_none(raw.get("JobSalaryRangeText")) or text_or_none(
        raw.get("JobSalaryRange")
    )
    if salary_text and salary_text not in {"0", "--", "N/A", "NA"}:
        return salary_text

    min_salary = integer_or_none(raw.get("JobSalaryMinSalary"))
    max_salary = integer_or_none(raw.get("JobSalaryMaxSalary"))
    if min_salary and max_salary and min_salary != max_salary:
        return f"Tk. {min_salary:,} - {max_salary:,}"
    if min_salary or max_salary:
        return f"Tk. {(min_salary or max_salary):,}"
    return None


async def fetch_list_page(
    client: httpx.AsyncClient,
    page: int,
    rpp: int,
) -> dict[str, Any]:
    response = await client.get(
        LIST_API_URL,
        params={"isPro": 0, "rpp": rpp, "pg": page},
    )
    if response.status_code != 200:
        raise BdJobsScraperError(f"BDJobs list API returned {response.status_code}")

    data = response.json()
    if data.get("statuscode") != "1":
        raise BdJobsScraperError(data.get("message") or "BDJobs list API failed")
    return data


def list_candidates_from_page(page_data: dict[str, Any]) -> list[dict[str, Any]]:
    raw_jobs = [
        *page_data.get("data", []),
        *page_data.get("premiumData", []),
    ]
    candidates: list[dict[str, Any]] = []
    for raw in raw_jobs:
        if not isinstance(raw, dict):
            continue
        job_id = text_or_none(raw.get("Jobid") or raw.get("JobId"))
        if not job_id:
            continue
        if boolean_or_none(raw.get("isEarlyAccess")) is True:
            continue
        if boolean_or_none(raw.get("OnlineJob")) is False:
            continue
        candidates.append(raw)
    return candidates


async def fetch_detail_job(
    client: httpx.AsyncClient,
    job_id: str,
) -> dict[str, Any] | None:
    response = await client.get(
        DETAIL_API_URL,
        params={"jobId": job_id, "ln": 1, "IsCorporate": "false"},
    )
    if response.status_code != 200:
        raise BdJobsScraperError(f"BDJobs detail API returned {response.status_code}")

    data = response.json()
    if data.get("statuscode") != "0":
        return None

    raw_jobs = data.get("data")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        return None

    detail = raw_jobs[0]
    return detail if isinstance(detail, dict) else None


def normalize_detail_job(
    detail: dict[str, Any],
    list_job: dict[str, Any] | None = None,
) -> BdJob | None:
    list_job = list_job or {}

    job_id = text_or_none(detail.get("JobId") or list_job.get("Jobid"))
    title = text_or_none(detail.get("JobTitle") or list_job.get("jobTitle"))
    company_name = text_or_none(
        detail.get("CompnayName")
        or detail.get("CompanyNameENG")
        or list_job.get("companyName")
    )
    location = text_or_none(detail.get("JobLocation") or list_job.get("location"))
    workplace = text_or_none(detail.get("JobWorkPlace") or list_job.get("WorkPlace"))
    deadline_at = text_or_none(detail.get("DeadlineDB") or list_job.get("deadlineDB"))
    deadline = text_or_none(detail.get("Deadline") or list_job.get("deadline"))
    job_description = strip_html(detail.get("JobDescription"))
    is_closed = boolean_or_none(detail.get("Closed"))
    is_online = boolean_or_none(detail.get("OnlineJob"))

    if (
        not job_id
        or not title
        or not company_name
        or not location
        or not workplace
        or not job_description
        or len(job_description) < MIN_DESCRIPTION_CHARS
        or str(detail.get("JobFound")).strip().lower() != "true"
        or str(detail.get("error")).strip() not in {"", "0"}
        or is_closed is True
        or is_online is not True
        or not deadline_is_valid(deadline_at or deadline)
    ):
        return None

    skills = [
        *split_csv(detail.get("SkillsRequired")),
        *split_csv(detail.get("SuggestedSkills")),
    ]
    salary_range = salary_range_from_detail(detail)

    return BdJob(
        job_id=job_id,
        title=title,
        company_name=company_name,
        posted_at=detail.get("PostedOn") or list_job.get("publishDate"),
        deadline=deadline,
        deadline_at=deadline_at,
        vacancies=detail.get("JobVacancies") or list_job.get("Vacancies"),
        job_description=job_description,
        education_requirements=strip_html(detail.get("EducationRequirements")),
        experience=strip_html(detail.get("experience")),
        location=location,
        job_nature=detail.get("JobNature") or list_job.get("JobType"),
        workplace=workplace,
        category_id=detail.get("CategoryID") or list_job.get("Cat_id"),
        salary_range=salary_range,
        salary_min=integer_or_none(detail.get("JobSalaryMinSalary")),
        salary_max=integer_or_none(detail.get("JobSalaryMaxSalary")),
        salary_type=salary_period(salary_range),
        salary_negotiable=bool(
            salary_range and "negotiable" in salary_range.lower()
        ),
        benefits=strip_html(detail.get("JobOtherBenifits")),
        skills=list(dict.fromkeys(skills)),
        company_address=strip_html(detail.get("CompanyAddress")),
        company_website=text_or_none(detail.get("CompanyWeb")),
        apply_instruction=strip_html(
            detail.get("ApplyInstruction")
            or detail.get("HardCopy")
            or detail.get("WalkInInterview")
        ),
        apply_redirect_url=text_or_none(detail.get("ApplyRedirectUrl")),
        is_closed=is_closed,
        is_online=is_online,
        is_verified=boolean_or_none(detail.get("Verified")),
        company_logo=detail.get("JobLOgoName") or list_job.get("logoUrl"),
        apply_url=source_url(job_id),
        source_url=source_url(job_id),
        raw={"list": list_job, "detail": detail},
    )


def empty_data(source: str = "empty") -> dict[str, Any]:
    return {
        "last_fetch_time": None,
        "next_fetch_time": None,
        "jobs": [],
        "total_records_found": 0,
        "total_pages": None,
        "source": source,
    }


def load_db() -> dict[str, Any]:
    if not DB_PATH.exists():
        return empty_data()

    try:
        with DB_PATH.open(encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError):
        return empty_data("invalid")

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("jobs"), list)
    ):
        return empty_data("invalid")

    return data


def write_db(data: dict[str, Any]) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = DB_PATH.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    tmp_path.replace(DB_PATH)


def get_cached_jobs(*, limit: int, pages: int) -> JobsResponse:
    data = load_db()
    raw_jobs = data.get("jobs", [])
    jobs: list[BdJob] = []
    for cached in raw_jobs:
        try:
            job = BdJob.model_validate(cached)
        except ValidationError:
            continue
        if (
            job.is_verified is True
            and job.is_online is True
            and job.is_closed is not True
            and deadline_is_valid(job.deadline_at or job.deadline)
        ):
            jobs.append(job)
            if len(jobs) == limit:
                break
    if not jobs:
        raise BdJobsScraperError("No active verified BDJobs jobs in cache")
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
    seen_job_ids: set[str] = set()
    total_records_found: int | None = None
    total_pages: int | None = None

    headers = {
        "User-Agent": "reel-recruits-bd-job-scraper/0.1 (+internal importer)",
        "Accept": "application/json",
    }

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

            for candidate in list_candidates_from_page(page_data):
                job_id = str(candidate.get("Jobid") or candidate.get("JobId") or "")
                if not job_id or job_id in seen_job_ids:
                    continue
                seen_job_ids.add(job_id)

                if settings.request_delay_seconds > 0:
                    await asyncio.sleep(settings.request_delay_seconds)

                detail = await fetch_detail_job(client, job_id)
                if detail is None:
                    continue

                normalized = normalize_detail_job(detail, candidate)
                if normalized is None:
                    continue

                jobs.append(normalized)
                if len(jobs) >= limit:
                    break

            if len(jobs) >= limit:
                break

    if not jobs:
        raise BdJobsScraperError("BDJobs returned no verified public jobs")

    return JobsResponse(
        jobs=jobs[:limit],
        fetched=min(len(jobs), limit),
        requested_limit=limit,
        pages_requested=pages,
        total_records_found=total_records_found,
        total_pages=total_pages,
    )


async def refresh_cache(
    settings: Settings,
    *,
    limit: int,
    start_page: int,
    pages: int,
    rpp: int,
) -> JobsResponse:
    async with _refresh_lock:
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
        logger.info("fetched %s new jobs", response.fetched)
        return response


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

    current_data = load_db()
    if not is_refresh_due(current_data):
        return

    try:
        await refresh_cache(settings, limit=limit, start_page=start_page, pages=pages, rpp=rpp)
    except (BdJobsScraperError, httpx.HTTPError) as error:
        logger.warning("BDJobs cache refresh failed: %s", error)
