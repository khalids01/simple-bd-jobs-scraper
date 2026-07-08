from typing import Any

from pydantic import BaseModel, Field


class BdJob(BaseModel):
    job_id: str
    title: str
    company_name: str | None = None
    posted_at: str | None = None
    deadline: str | None = None
    deadline_at: str | None = None
    vacancies: int | str | None = None
    job_description: str | None = None
    education_requirements: str | None = None
    experience: str | None = None
    location: str | None = None
    job_nature: str | None = None
    workplace: str | None = None
    category_id: int | str | None = None
    salary_range: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_type: str | None = None
    salary_negotiable: bool | None = None
    benefits: str | None = None
    skills: list[str] = Field(default_factory=list)
    company_address: str | None = None
    company_website: str | None = None
    apply_instruction: str | None = None
    apply_redirect_url: str | None = None
    is_closed: bool | None = None
    is_online: bool | None = None
    is_verified: bool | None = None
    company_logo: str | None = None
    apply_url: str | None = None
    source_url: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class JobsResponse(BaseModel):
    jobs: list[BdJob]
    fetched: int
    requested_limit: int
    pages_requested: int
    total_records_found: int | None = None
    total_pages: int | None = None
