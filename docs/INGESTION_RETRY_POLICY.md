# Ingestion retry policy

Security and unsupported-input failures are terminal REJECTED jobs and are not retried. Storage, database, and unexpected processing failures are classified as infrastructure failures and retried with bounded exponential backoff (base 30 seconds, capped at 300 seconds, with jitter), up to `PROJECT_MAX_INGESTION_ATTEMPTS` / job `max_attempts`.

The existing owner-scoped version retry endpoint schedules eligible FAILED versions after its database transaction commits. It does not process work in the request. REJECTED and RUNNING jobs cannot be retried. Retry reuses the same ProjectVersion and original ZIP and writes into a unique attempt staging directory. With no persistent polling loop, a delayed retry starts at a later scheduling opportunity, such as a status poll, a new job submission, or administrative recovery.
