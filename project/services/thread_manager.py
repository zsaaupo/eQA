"""Bounded, process-local thread pool for ingestion jobs."""
from __future__ import annotations

import atexit
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Callable

from django.conf import settings

logger = logging.getLogger(__name__)


class IngestionThreadManager:
    def __init__(self, executor=None):
        self._lock = threading.RLock()
        self._executor = executor or ThreadPoolExecutor(
            max_workers=max(1, int(getattr(settings, "INGESTION_THREAD_POOL_SIZE", 2))),
            thread_name_prefix="project-ingestion",
        )
        self._futures: dict[str, Future] = {}
        self._closed = False

    def submit(self, job_id: str) -> bool:
        from .ingestion_service import process_ingestion_job

        return self.submit_task(str(job_id), lambda: process_ingestion_job(str(job_id)))

    def submit_task(self, key: str, task: Callable[[], object]) -> bool:
        """Submit once per key, respecting active and queued capacity limits."""
        with self._lock:
            if self._closed:
                logger.error("Ingestion task rejected because manager is shut down key=%s", key)
                return False
            previous = self._futures.get(key)
            if previous is not None and not previous.done():
                return True
            active = sum(future.running() for future in self._futures.values())
            queued = sum(not future.running() and not future.done() for future in self._futures.values())
            max_active = max(1, int(getattr(settings, "INGESTION_MAX_ACTIVE_JOBS", 2)))
            max_pending = max(0, int(getattr(settings, "INGESTION_MAX_PENDING_JOBS", 10)))
            if active >= max_active or queued >= max_pending:
                logger.info("Ingestion queue is at capacity; job remains pending key=%s", key)
                return False
            try:
                future = self._executor.submit(task)
            except Exception:
                logger.exception("Could not submit ingestion task key=%s", key)
                return False
            self._futures[key] = future
            future.add_done_callback(lambda finished, task_key=key: self._completed(task_key, finished))
            return True

    def _completed(self, key: str, future: Future) -> None:
        try:
            error = future.exception()
        except BaseException as exc:
            error = exc
        if error is not None:
            logger.error("Ingestion background task failed key=%s", key, exc_info=(type(error), error, error.__traceback__))
        with self._lock:
            if self._futures.get(key) is future:
                self._futures.pop(key, None)
        if key != "__recovery__":
            from django.db import close_old_connections
            close_old_connections()
            try:
                from .ingestion_recovery import schedule_pending_jobs
                schedule_pending_jobs()
            except Exception:
                logger.exception("Could not refill ingestion thread queue after completion")
            finally:
                close_old_connections()

    def health(self) -> dict[str, int | bool]:
        with self._lock:
            active = sum(future.running() for future in self._futures.values())
            queued = sum(not future.running() and not future.done() for future in self._futures.values())
            return {"closed": self._closed, "active": active, "queued": queued,
                    "tracked": len(self._futures),
                    "max_active": max(1, int(getattr(settings, "INGESTION_MAX_ACTIVE_JOBS", 2))),
                    "max_pending": max(0, int(getattr(settings, "INGESTION_MAX_PENDING_JOBS", 10)))}

    def shutdown(self, wait_for_running: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            futures = tuple(self._futures.values())
        timeout = max(0, int(getattr(settings, "INGESTION_THREAD_SHUTDOWN_WAIT", 30)))
        if wait_for_running:
            _, unfinished = wait(futures, timeout=timeout)
            if unfinished:
                logger.warning("Ingestion shutdown wait expired; %s tasks remain", len(unfinished))
        self._executor.shutdown(wait=False, cancel_futures=True)


_manager = None
_manager_lock = threading.Lock()


def get_ingestion_manager() -> IngestionThreadManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = IngestionThreadManager()
            atexit.register(_manager.shutdown)
        return _manager
