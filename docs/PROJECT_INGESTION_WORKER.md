# Project ingestion worker

Normal operation uses Django-managed background threads. Run `python manage.py runserver`; the upload endpoint stores the ZIP, creates the job, returns HTTP 202, and submits the job after its database transaction commits. No persistent worker terminal is required.

The bounded thread manager lives in `project/services/thread_manager.py`. Single-job orchestration lives in `project/services/ingestion_service.py`; database claiming, fencing, retry classification, and snapshot verification remain in `project/worker.py`, while ZIP safety and publication remain in `project/intake.py`.

`python manage.py process_project_jobs` remains as a manual compatibility command, not a normal-operation requirement. Use `python manage.py recover_project_jobs` for one-shot administrative reconciliation. See `thread_based_ingestion.md` and `ingestion_recovery.md` for process and restart limits.
