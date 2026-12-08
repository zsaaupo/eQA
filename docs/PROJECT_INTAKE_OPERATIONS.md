# Project intake operations

## Local Windows startup

In one PowerShell window from `C:\eQA`:

```powershell
python manage.py migrate
python manage.py runserver
```

In a second window:

```powershell
python manage.py process_project_jobs
```

For one queued job, use `python manage.py process_project_jobs --once`. To select a job, add `--job-id <uuid>`. The API upload response does not start a process; a running worker is required to consume the queue.

## Limits

Configure `PROJECT_STORAGE_ROOT`, `MAX_PROJECT_UPLOAD_SIZE`, `MAX_PROJECT_EXTRACTED_SIZE`, `MAX_PROJECT_FILE_SIZE`, `MAX_PROJECT_FILE_COUNT`, `MAX_PROJECT_DIRECTORY_COUNT`, `MAX_ZIP_COMPRESSION_RATIO`, `MAX_PROJECT_PATH_LENGTH`, user quota/job limits, free-disk reserve, and lease/poll settings in deployment settings or environment-backed settings.

## Deployment notes

Use a process supervisor to keep one worker running with SQLite. Configure reverse-proxy request-body limits to match the Django upload cap. Restrict NTFS ACLs on Windows storage or filesystem ownership/modes on POSIX. The current implementation is local-filesystem/SQLite oriented and does not implement distributed workers, object storage, or a Windows ACL editor.
