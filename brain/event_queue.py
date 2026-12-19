"""Non-blocking, idempotent event queue for AI Brain observation."""
from collections import deque
import logging
import queue
import threading
from typing import Callable, Deque, Dict, List

from brain.events import BrainEvent


logger = logging.getLogger("trt_brain.queue")


class BrainEventQueue:
    """Thread-safe async event queue that never blocks live order execution."""

    def __init__(self, maxsize: int = 2000, dedupe_window: int = 5000):
        self._queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self._handlers: List[Callable[[BrainEvent], None]] = []
        self._seen_ids: Deque[str] = deque(maxlen=dedupe_window)
        self._seen_set: set = set()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self.processed_count: int = 0
        self.dropped_count: int = 0
        self.duplicate_count: int = 0
        self.error_count: int = 0

    def register_handler(self, handler: Callable[[BrainEvent], None]) -> None:
        with self._lock:
            self._handlers.append(handler)

    def start(self) -> None:
        with self._lock:
            if self._worker and self._worker.is_alive():
                return
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._run,
                name="TRTBrainEventWorker",
                daemon=True,
            )
            self._worker.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=timeout)

    def enqueue(self, event: BrainEvent) -> bool:
        """Non-blocking enqueue; drops on full queue rather than delaying SL/TP."""
        with self._lock:
            if event.event_id in self._seen_set:
                self.duplicate_count += 1
                return False
            if len(self._seen_ids) == self._seen_ids.maxlen:
                evicted = self._seen_ids.popleft()
                self._seen_set.discard(evicted)
            self._seen_ids.append(event.event_id)
            self._seen_set.add(event.event_id)

        try:
            self._queue.put_nowait(event)
            return True
        except queue.Full:
            self.dropped_count += 1
            logger.warning("BrainEventQueue full; dropped event %s", event.event_id)
            return False

    def flush(self, timeout: float = 2.0) -> None:
        """Drain currently queued items (useful for unit tests)."""
        import time

        deadline = time.monotonic() + timeout
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.01)

    def _run(self) -> None:
        while not self._stop_event.is_set() or not self._queue.empty():
            try:
                event = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue

            try:
                with self._lock:
                    handlers = list(self._handlers)
                for fn in handlers:
                    try:
                        fn(event)
                    except Exception as exc:
                        self.error_count += 1
                        logger.exception("Brain handler error on %s: %s", event.event_id, exc)
                self.processed_count += 1
            finally:
                self._queue.task_done()

    def stats(self) -> Dict[str, int]:
        return {
            "queued": self._queue.qsize(),
            "processed": self.processed_count,
            "dropped": self.dropped_count,
            "duplicates": self.duplicate_count,
            "errors": self.error_count,
        }
