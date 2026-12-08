# Ingestion recovery

When the first project API request arrives after process startup, the application submits one recovery task to the bounded thread pool. Recovery is single flight within that process. It reconciles expired `RUNNING` and `FINALIZING` jobs, verifies published snapshots before repairing database state, quarantines invalid snapshots, cleans old staging data, and schedules due `PENDING` jobs.

The database lease and generation checks prevent a stale attempt from publishing after ownership changes. A valid published snapshot can repair metadata after a crash between filesystem publication and job completion. An incomplete snapshot is never marked ready.

There is no persistent polling loop. Due retry jobs are scheduled on startup recovery, when an eligible upload/process/retry request occurs, and when a thread finishes. The existing status endpoint can also schedule its owned due pending job, so browser polling provides another opportunity. If no request or administrator recovery occurs after a retry delay, the job remains pending until the next opportunity.

Administrators can run a one-shot reconciliation manually:

```powershell
python manage.py recover_project_jobs
```

Recovery work may hash large snapshots and is submitted to the executor, so the triggering request does not wait for that work. Active threads cannot survive Django process termination; stale leases are recovered on a later startup request or by the command above.
