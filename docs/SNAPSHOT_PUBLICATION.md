# Snapshot publication

The original immutable ZIP remains at `projects/<project_uuid>/versions/<version_uuid>/source/original.zip`.

An attempt builds a self-contained staging tree:

```text
.staging/<job_uuid>/attempt_<attempt>_<lease-generation>/snapshot/
  workspace/extracted_project/
  metadata/manifest.json
```

After extraction, hashes, and manifest generation, the worker validates its lease, changes the job and version to FINALIZING, then renames the whole `snapshot` directory into `projects/<project_uuid>/versions/<version_uuid>/snapshot`. Staging and final paths are below the same storage root so the rename is on the same volume. Existing final snapshots are never overwritten.

The rename and database commit are not one ACID transaction. If publication succeeds but database completion is interrupted, stale-job reconciliation verifies the manifest and file hashes, then repairs version/job metadata. If publication is incomplete, the version is not marked READY and a bounded retry is scheduled.
