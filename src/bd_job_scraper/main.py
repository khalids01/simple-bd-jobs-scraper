from fastapi import BackgroundTasks, Depends, FastAPI, Query

from .models import JobsResponse
from .scraper import get_cached_jobs, refresh_cache_if_due
from .settings import Settings, get_settings

app = FastAPI(
    title="BD Job Scraper",
    version="0.1.0",
    description="Internal API wrapper for importing Bangladesh jobs from BDJobs.",
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/jobs", response_model=JobsResponse)
async def jobs(
    background_tasks: BackgroundTasks,
    limit: int | None = Query(default=None, ge=1, le=500),
    page: int = Query(default=1, ge=1),
    pages: int | None = Query(default=None, ge=1, le=20),
    rpp: int | None = Query(default=None, ge=1, le=50),
    settings: Settings = Depends(get_settings),
) -> JobsResponse:
    effective_limit = limit or settings.default_limit
    effective_pages = pages or settings.default_pages
    effective_rpp = rpp or settings.default_rpp

    response = get_cached_jobs(
        limit=effective_limit,
        pages=effective_pages,
    )
    background_tasks.add_task(
        refresh_cache_if_due,
        settings,
        limit=effective_limit,
        start_page=page,
        pages=effective_pages,
        rpp=effective_rpp,
    )
    return response
