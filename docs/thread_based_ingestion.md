# Thread based project ingestion

The upload API stores the original ZIP privately, creates its `ProjectVersion` and `ProjectIngestionJob` in a database transaction, and returns HTTP 202. After commit, Django submits the job to a bounded `ThreadPoolExecutor`; extraction does not run in the request.

The defaults are two active threads, at most ten queued jobs, and a two-task active cap. The in-memory manager prevents duplicate submissions in one Django process. The database claim and lease generation remain authoritative. An executor queue limit is enforced before submitting because `ThreadPoolExecutor` itself has an unbounded queue.

The worker thread closes stale Django database connections before and after a job. It claims with a conditional database update, then reuses the existing ZIP validation, streaming extraction, hash, manifest, staging, and atomic publication pipeline. The API response and status polling contract stay unchanged.

Run the application normally from the repository root:

```powershell
python manage.py migrate
python manage.py runserver
```

No separate project ingestion terminal, Celery, or Redis is required. The optional `process_project_jobs` command remains available for manual compatibility, but normal uploads do not depend on it.

## Limits

Threads are process local. Django restarts terminate active extraction, and a thread pool does not coordinate its capacity across multiple Django processes. Deploy this design as one Django process with SQLite. Multiple web workers require a shared task system or other cross-process coordination.
