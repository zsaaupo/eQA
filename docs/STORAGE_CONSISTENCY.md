# Storage consistency and recovery

The database is authoritative for project ownership, version metadata, job status, leases, and progress. Private filesystem storage contains original ZIPs and published snapshots. No public download route is provided.

`recover_stale_jobs()` checks expired leases. A complete published snapshot is reconciled into database metadata; otherwise the job is retried within its attempt limit. A periodic scan checks that READY versions still have their expected snapshot and manifest. Old staging trees for non-active jobs are removed only after the configured retention period. Historical finalized snapshots are not cleanup targets.

Filesystem rename and database commit cannot be made jointly atomic with the current local storage and SQLite design. Recovery handles the interruption boundary. Full disaster recovery, backup/restore coordination, and object-storage consistency are deployment responsibilities.
