# bd-job-scraper

FastAPI service that exposes recent Bangladesh job listings from BDJobs as JSON so the Nest backend can import them as an external provider.

The endpoint shape is based on the public BDJobs API flow documented by [`Aryan3212/bdjobs-scraper`](https://github.com/Aryan3212/bdjobs-scraper). That repository has no license file at the time this service was created, so this app does not vendor or copy its source.

The service keeps a tiny file-backed cache in `db.json`. Every `/jobs` request returns the currently cached verified data immediately. After sending the response, it checks `next_fetch_time`; if a refresh is due, it fetches fresh BDJobs data in the background and replaces the cached jobs in `db.json`. If the cache is empty, it fetches verified jobs synchronously; if BDJobs cannot provide verified jobs, the endpoint returns an error instead of serving demo or stale fallback data.

## Endpoints

```text
GET http://localhost:8010/health
GET http://localhost:8010/jobs?limit=100&page=1&pages=2&rpp=50
GET http://localhost:8010/docs
```

## Config

Set `BDJOBS_CACHE_PATH` to a writable JSON file to override the local `db.json`
cache. Containers use `/data/db.json`. Edit `config.json` for fetch settings:

```json
{
  "request_delay_seconds": 0.25,
  "request_timeout_seconds": 20,
  "refresh_interval_seconds": 21600,
  "default_limit": 20,
  "default_pages": 4,
  "default_rpp": 50,
  "fetchOnStart": true
}
```

Set `fetchOnStart` to `true` to scrape and store verified BDJobs jobs when the service starts. Set it to `false` to fetch only when `/jobs` is requested and the cache is empty or due.

`db.json` stores:

```json
{
  "last_fetch_time": null,
  "next_fetch_time": null,
  "jobs": [],
  "total_records_found": 0,
  "total_pages": null,
  "source": "empty"
}
```

## Dev

```bash
uv sync
uv run python -m uvicorn bd_job_scraper.main:app --reload --host 0.0.0.0 --port 8010
```

Try it:

```bash
curl 'http://localhost:8010/health'
curl 'http://localhost:8010/jobs?limit=20'
```

## Prod

For the VPS, bind to localhost so only local services can access it:

```bash
uv sync --no-dev
uv run python -m uvicorn bd_job_scraper.main:app --host 127.0.0.1 --port 8010
```

## Podman/Docker

```bash
podman build -t bd-job-scraper .
podman run -d --name bd-job-scraper --restart unless-stopped \
  -p 127.0.0.1:8010:8010 -v bd-job-scraper-cache:/data bd-job-scraper
```

Replace, rebuild, and run detached:

```bash
./deploy.sh
```

Stop it:

```bash
podman stop bd-job-scraper
podman rm bd-job-scraper
```

## Backend Env

Point the Nest backend at this local service:

```bash
BRAND=REEL_RECRUITS
BDJOBS_SYNC_ENABLED=true
BDJOBS_SYNC_ON_START=true
BDJOBS_SCRAPER_BASE_URL=http://127.0.0.1:8010
BDJOBS_SYNC_FETCH_LIMIT=20
BDJOBS_SYNC_SCAN_PAGES=4
BDJOBS_SYNC_MAX_JOBS=500
```

Use the loopback URL when the backend process runs directly on the same host.
For a containerized backend, attach both containers to the same private user-defined network and set
`BDJOBS_SCRAPER_BASE_URL=http://bd-job-scraper:8010`. Keep port 8010 off the public network.
Leave other brands' BDJobs configuration disabled.

Before enabling the import, verify the feed from the VPS:

```text
curl -fsS http://127.0.0.1:8010/health
curl -fsS 'http://127.0.0.1:8010/jobs?limit=20&pages=4' | jq '{fetched, reachable: (.jobs | length > 0)}'
```

If `/jobs` returns 503 and the scraper log shows an upstream HTTP 403, BDJobs
is declining requests. Keep the import disabled until an authorized feed is available.
`/health` only indicates that the service is running. A fresh container starts with an empty
cache, and the service excludes expired, closed, and unverified cached jobs.

Restart the Reel Recruits backend after enabling the variables. Expect a `BDJobs import
finished for REEL_RECRUITS (BD)` log with `failed=0` and a positive fetched count.
Check the public `/jobs` page using the External source filter and verify a listing opens the original BDJobs posting.
The backend runs the import every eight hours after startup.
