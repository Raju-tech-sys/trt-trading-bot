"""Main controller for T.R Technology AI Brain (starts in read-only OBSERVER mode)."""
import logging
from typing import Any, Callable, Dict, Optional

from brain.config import BrainConfig, BrainMode
from brain.event_queue import BrainEventQueue
from brain.events import BrainEvent


def _configure_logger() -> logging.Logger:
    logger = logging.getLogger("trt_brain")
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


class AIBrainController:
    """Non-blocking, modular observer & intelligence coordinator."""

    def __init__(self, config: Optional[BrainConfig] = None):
        self.logger = _configure_logger()
        self.config = config or BrainConfig.from_yaml()
        self.config.safety.validate()
        self.event_queue = BrainEventQueue()

    def start(self) -> None:
        if not self.config.enabled:
            self.logger.info("AI Brain disabled by configuration.")
            return
        self.event_queue.start()
        self.logger.info(
            "AI Brain started | version=%s mode=%s read_only=%s",
            self.config.version,
            self.config.mode.value,
            self.config.read_only,
        )

    def stop(self) -> None:
        self.event_queue.stop()

    def register_handler(self, handler: Callable[[BrainEvent], None]) -> None:
        self.event_queue.register_handler(handler)

    def emit(self, event: BrainEvent) -> bool:
        """Emit an event asynchronously without blocking caller execution."""
        if not self.config.enabled:
            return False
        return self.event_queue.enqueue(event)

    def evaluate_signal(self, signal_data: Dict[str, Any]) -> Dict[str, Any]:
        """In OBSERVER mode, always passes through existing strategy signal unchanged."""
        if self.config.mode == BrainMode.OBSERVER or self.config.read_only:
            return {
                "mode": self.config.mode.value,
                "decision_applied": False,
                "action": "OBSERVE_ONLY",
                "signal_id": signal_data.get("signal_id"),
            }
        return {
            "mode": self.config.mode.value,
            "decision_applied": False,
            "action": "OBSERVE_ONLY",
            "signal_id": signal_data.get("signal_id"),
        }

    def health(self) -> Dict[str, Any]:
        return {
            "name": self.config.name,
            "version": self.config.version,
            "enabled": self.config.enabled,
            "mode": self.config.mode.value,
            "read_only": self.config.read_only,
            "queue": self.event_queue.stats(),
        }
