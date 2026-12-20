"""The worker process.

    uv run jobqueue-worker

Each loop claims one job, runs its handler, and records success or failure. A background
thread renews the lease while the handler runs. If this process dies, the lease expires and
another worker claims the job. The finish step writes only if this worker still owns the
lease, so a job whose lease was stolen cannot be completed twice by the original worker.
"""

import logging
import os
import signal
import socket
import threading
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from jobqueue.claim import claim_job, renew_lease, retry_at
from jobqueue.db import make_engine, make_session_factory
from jobqueue.handlers import run_handler
from jobqueue.models import Job, JobCompletion, JobHandlerStart
from jobqueue.settings import Settings
from jobqueue.states import JobStatus

DEFAULT_LEASE_SECONDS = 30.0
DEFAULT_POLL_SECONDS = 0.2


def worker_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


class Worker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        worker_id: str | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
    ) -> None:
        self.session_factory = session_factory
        self.worker_id = worker_id or worker_name()
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                # A database restart drops connections. Keep polling; pool_pre_ping replaces
                # the dead ones on the next checkout.
                logging.getLogger("jobqueue.worker").exception("worker loop error")
                self._stop.wait(self.poll_seconds)
                continue
            if not worked:
                self._stop.wait(self.poll_seconds)

    def run_once(self) -> bool:
        """Claim and run one job. Return False if there was nothing to claim."""
        with self.session_factory() as session:
            job = claim_job(session, self.worker_id, self.lease_seconds)
        if job is None:
            return False

        with self.session_factory() as session:
            session.add(JobHandlerStart(job_id=job.id))
            session.commit()

        stop_heartbeat = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat, args=(job.id, stop_heartbeat), daemon=True
        )
        heartbeat.start()
        try:
            result = run_handler(job.kind, job.payload)
            error = None
        except Exception as exc:
            result = None
            error = f"{type(exc).__name__}: {exc}"
        finally:
            stop_heartbeat.set()
            heartbeat.join(timeout=self.lease_seconds)

        self._finish(job.id, result, error)
        return True

    def _heartbeat(self, job_id, stop: threading.Event) -> None:
        interval = max(self.lease_seconds / 3, 0.1)
        while not stop.wait(interval):
            with self.session_factory() as session:
                if not renew_lease(session, job_id, self.worker_id, self.lease_seconds):
                    return

    def _finish(self, job_id, result, error: str | None) -> None:
        with self.session_factory() as session:
            job = session.scalar(
                select(Job)
                .where(
                    Job.id == job_id,
                    Job.worker_id == self.worker_id,
                    Job.status == JobStatus.RUNNING.value,
                )
                .with_for_update()
            )
            if job is None:
                # The lease expired and another worker took the job. Do not write a result.
                session.rollback()
                return
            if error is None:
                job.succeed(result)
                session.add(JobCompletion(job_id=job.id, worker_id=self.worker_id))
            else:
                job.fail(error, retry_at=retry_at(job.attempts))
            job.lease_expires_at = None
            job.worker_id = None
            session.commit()


def main() -> None:
    settings = Settings.from_env()
    factory = make_session_factory(make_engine(settings.database_url))
    worker = Worker(
        factory,
        lease_seconds=float(os.environ.get("JOBQUEUE_LEASE_SECONDS", DEFAULT_LEASE_SECONDS)),
        poll_seconds=float(os.environ.get("JOBQUEUE_POLL_SECONDS", DEFAULT_POLL_SECONDS)),
    )

    def handle_stop(signum, frame) -> None:
        worker.stop()

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)
    worker.run_forever()
