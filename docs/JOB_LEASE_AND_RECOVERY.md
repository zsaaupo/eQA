# Job leases and recovery

Each claim assigns a worker UUID, heartbeat time, expiration time, and incremented lease generation. Claims use a conditional database update; SQLite row locks are not assumed. Heartbeats extend the lease and update extraction counters periodically. Extraction checks the worker and generation before finalization. A stale generation cannot publish or update job completion.

Defaults are in `eQA/settings.py`: 120-second lease, 15-second heartbeat, 3-second polling, and three attempts. The worker checks stale RUNNING/FINALIZING jobs on each poll. If a complete final snapshot verifies, recovery completes database metadata. Otherwise it schedules bounded retry or marks the job failed when attempts are exhausted. Abandoned staging directories are retained for 24 hours before cleanup.

Recovery is submitted once after the first project API request in a Django process, and can also be run with `python manage.py recover_project_jobs`. It reconciles expired leases, hashes snapshot files before stale-finalization recovery, and checks READY snapshots for consistency. Due pending jobs are scheduled after recovery. Threads do not survive Django restarts; see `ingestion_recovery.md` for retry scheduling limits.
