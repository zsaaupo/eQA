# Ingestion operations

## Normal operation

From the repository root:

```powershell
python manage.py migrate
python manage.py runserver
```

Uploads return HTTP 202 and are scheduled after the upload transaction commits. The existing frontend polls `GET /project/api/ingestion-jobs/<job_uuid>/` for status, stage, attempt count, file counts, bytes, and errors. Retryable failures use the existing version retry endpoint. Security/input failures are terminal `REJECTED` jobs.

## Capacity and recovery

`INGESTION_THREAD_POOL_SIZE`, `INGESTION_MAX_ACTIVE_JOBS`, and `INGESTION_MAX_PENDING_JOBS` bound the process-local executor and queue. `INGESTION_AUTO_RECOVERY` controls startup recovery, and `INGESTION_THREAD_SHUTDOWN_WAIT` controls the graceful shutdown wait. Database lease, heartbeat, and retry settings remain in `eQA/settings.py`.

Use `python manage.py recover_project_jobs` for a one-shot administrative reconciliation. The persistent worker command is not needed for normal operation.

## Limitations

Threads end when the Django process stops; active attempts are not preserved in memory. Recovery verifies artifacts and retries eligible jobs after the next project API request or manual recovery. Multiple Django processes each have their own executor and queue. This configuration assumes one Django process using SQLite; do not treat it as safe global concurrency control for a multi-process deployment.
