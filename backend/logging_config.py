import asyncio
import datetime
import json
import logging
import sys
import threading
from collections import deque
from typing import Deque, Dict, Optional, Set, Tuple

from fastapi import Request

from . import time_utils
from .config import config_manager

_LOGGER = logging.getLogger(__name__)


class TimezoneFormatter(logging.Formatter):
    """Formats log timestamps in the user's configured timezone."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cached_tz: Optional[str] = None
        self._cached_tz_obj = None
        self._lock = threading.Lock()

    def formatTime(self, record, datefmt=None):
        dt = datetime.datetime.fromtimestamp(record.created, tz=datetime.timezone.utc)
        tz_str = config_manager.settings.get("timezone", "UTC") if config_manager.settings else "UTC"

        with self._lock:
            if tz_str != self._cached_tz or self._cached_tz_obj is None:
                self._cached_tz_obj = time_utils.get_timezone(config_manager)
                self._cached_tz = tz_str
            tz_obj = self._cached_tz_obj

        local_dt = dt.astimezone(tz_obj)
        if datefmt:
            return local_dt.strftime(datefmt)
        return local_dt.strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]


class LogStreamBroker:
    """Manages in-memory log history and Server-Sent Events (SSE) subscriber queues."""

    def __init__(self, initial_size: int = 200):
        clamped_size = max(10, min(5000, int(initial_size)))
        self.history: Deque[Dict[str, str]] = deque(maxlen=clamped_size)
        self.subscribers: Set[Tuple[asyncio.Queue, Optional[asyncio.AbstractEventLoop]]] = set()

    def update_history_size(self, new_size: int) -> None:
        """Dynamically resizes the in-memory log history deque."""
        try:
            size = max(10, min(5000, int(new_size)))
        except (TypeError, ValueError) as e:
            _LOGGER.warning(f"Invalid log_history_size value '{new_size}': {e}")
            return
        if size != self.history.maxlen:
            self.history = deque(self.history, maxlen=size)

    @staticmethod
    def _enqueue_entry(queue: asyncio.Queue, entry: Dict[str, str]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
                queue.task_done()
            except asyncio.QueueEmpty as e:
                sys.stderr.write(f"Log queue empty while dropping oldest entry: {e}\n")
        try:
            queue.put_nowait(entry)
        except asyncio.QueueFull as e:
            sys.stderr.write(f"Log queue full while enqueueing entry: {e}\n")

    def publish(self, entry: Dict[str, str]) -> None:
        """Appends a log entry to history and dispatches it to active SSE subscribers."""
        self.history.append(entry)
        if not self.subscribers:
            return
        for queue, loop in list(self.subscribers):
            try:
                if loop is not None and not loop.is_closed():
                    loop.call_soon_threadsafe(self._enqueue_entry, queue, entry)
                else:
                    self._enqueue_entry(queue, entry)
            except Exception as e:
                sys.stderr.write(f"LogStreamBroker publish error: {e}\n")

    async def stream(self, request: Request):
        """Yields historical logs as a batch, then streams live log entries via SSE."""
        client_queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as e:
            _LOGGER.debug(f"No running event loop when attaching log subscriber: {e}")
            loop = None

        subscriber = (client_queue, loop)
        self.subscribers.add(subscriber)

        try:
            initial_history = list(self.history)
            if initial_history:
                yield f"event: history\ndata: {json.dumps(initial_history)}\n\n"

            while True:
                if await request.is_disconnected():
                    _LOGGER.debug("Log stream client disconnected.")
                    break
                try:
                    log_entry = await asyncio.wait_for(client_queue.get(), timeout=15)
                    yield f"event: message\ndata: {json.dumps(log_entry)}\n\n"
                    client_queue.task_done()
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            self.subscribers.discard(subscriber)


class WebLogHandler(logging.Handler):
    """Custom logging handler that forwards formatted records to LogStreamBroker."""

    def __init__(self, broker: LogStreamBroker):
        super().__init__()
        self.broker = broker

    def emit(self, record: logging.LogRecord) -> None:
        log_entry = {"level": record.levelname, "message": self.format(record)}
        self.broker.publish(log_entry)


log_stream_broker = LogStreamBroker(
    initial_size=config_manager.settings.get("log_history_size", 200)
)
web_log_handler = WebLogHandler(log_stream_broker)
web_log_handler.setFormatter(
    TimezoneFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
)


def setup_logging() -> None:
    """Configures root logger handlers and levels dynamically from ConfigManager."""
    logging_settings = config_manager.settings.get("logging", {})
    log_levels = logging_settings.get("levels", {})
    app_log_level_name = str(log_levels.get("app", "INFO")).upper()
    resolved_level = getattr(logging, app_log_level_name, logging.INFO)

    root_logger = logging.getLogger()
    formatter = TimezoneFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    has_stream_handler = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, WebLogHandler)
        for h in root_logger.handlers
    )
    if not has_stream_handler:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

    first_setup = web_log_handler not in root_logger.handlers
    if first_setup:
        root_logger.addHandler(web_log_handler)

    root_logger.setLevel(resolved_level)
    for handler in root_logger.handlers:
        handler.setFormatter(formatter)

    if "log_history_size" in config_manager.settings:
        log_stream_broker.update_history_size(config_manager.settings["log_history_size"])

    logging.info(f"Logging configured. Application level: {app_log_level_name}")
    if first_setup:
        config_manager.warn_about_legacy_default_config()


def _on_config_updated(_settings: dict) -> None:
    setup_logging()


config_manager.register_listener(_on_config_updated)
