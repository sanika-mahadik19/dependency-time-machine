from __future__ import annotations

import socket
from urllib.parse import urlparse

from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "dependency_time_machine",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry=False,
    broker_connection_retry_on_startup=False,
    broker_transport_options={"socket_connect_timeout": 0.5, "max_retries": 0},
)


def is_broker_reachable(timeout_seconds: float = 0.2) -> bool:
    """Fast TCP probe to avoid blocking API requests when Redis is not running locally."""
    parsed = urlparse(settings.celery_broker_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=timeout_seconds):
            return True
    except OSError:
        return False
