"""Step 07 — Complete, idempotent Trade Event Logger."""
from datetime import datetime, timezone
from typing import Optional

from brain.events import BrainEvent, BrainEventType, ExitReason
from brain.memory.repository import BrainRepository


def _parse_utc(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


class TradeEventLogger:
    """Persists full position lifecycle events idempotently into trade_events."""

    def __init__(self, repo: BrainRepository):
        self.repo = repo

    def handle_event(self, event: BrainEvent) -> bool:
        """Persist a BrainEvent; enforces explicit exit reason on EXIT_COMPLETED."""
        reason_code = event.reason_code
        if event.event_type == BrainEventType.EXIT_COMPLETED and not reason_code:
            reason_code = ExitReason.UNKNOWN.value

        record = {
            "event_id": event.event_id,
            "trade_id": event.trade_id,
            "signal_id": event.signal_id,
            "event_type": event.event_type.value,
            "symbol": event.symbol,
            "direction": event.direction,
            "quantity": event.quantity,
            "price": event.price,
            "previous_value": event.previous_value,
            "new_value": event.new_value,
            "reason_code": reason_code,
            "source_component": event.source_component,
            "strategy_version": event.strategy_version,
            "exchange_timestamp_utc": _parse_utc(event.exchange_timestamp),
            "timestamp_utc": _parse_utc(event.timestamp_utc) or datetime.now(timezone.utc),
            "payload_json": event.payload,
        }
        return self.repo.save_trade_event(record)
