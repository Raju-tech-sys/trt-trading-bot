"""Typed lifecycle event definitions for T.R Technology AI Brain."""
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional
import uuid


class BrainEventType(str, Enum):
    SIGNAL_GENERATED = "SIGNAL_GENERATED"
    SIGNAL_ACCEPTED = "SIGNAL_ACCEPTED"
    SIGNAL_REJECTED = "SIGNAL_REJECTED"

    ENTRY_ORDER_CREATED = "ENTRY_ORDER_CREATED"
    ENTRY_ORDER_FILLED = "ENTRY_ORDER_FILLED"
    PARTIAL_ENTRY_FILL = "PARTIAL_ENTRY_FILL"

    SL_ORDER_CREATED = "SL_ORDER_CREATED"
    SL_ORDER_CONFIRMED = "SL_ORDER_CONFIRMED"
    SL_ORDER_FAILED = "SL_ORDER_FAILED"

    TP1_ORDER_CREATED = "TP1_ORDER_CREATED"
    TP1_PARTIAL_FILL = "TP1_PARTIAL_FILL"
    TP1_FILLED = "TP1_FILLED"

    TP2_ORDER_CREATED = "TP2_ORDER_CREATED"
    TP2_FILLED = "TP2_FILLED"

    BREAKEVEN_ACTIVATED = "BREAKEVEN_ACTIVATED"
    STOP_LOSS_MODIFIED = "STOP_LOSS_MODIFIED"

    REGIME_CHANGED = "REGIME_CHANGED"
    RISK_LIMIT_TRIGGERED = "RISK_LIMIT_TRIGGERED"

    EXIT_REQUESTED = "EXIT_REQUESTED"
    EXIT_PARTIAL_FILL = "EXIT_PARTIAL_FILL"
    EXIT_COMPLETED = "EXIT_COMPLETED"

    POSITION_RECONCILED = "POSITION_RECONCILED"
    EXCHANGE_ERROR = "EXCHANGE_ERROR"


class ExitReason(str, Enum):
    INITIAL_SL = "INITIAL_SL"
    TP1 = "TP1"
    TP2 = "TP2"
    BREAKEVEN_SL = "BREAKEVEN_SL"
    REGIME_CHANGE = "REGIME_CHANGE"
    RANGE_INVALIDATION = "RANGE_INVALIDATION"
    DAILY_RISK_EXIT = "DAILY_RISK_EXIT"
    EMERGENCY_EXIT = "EMERGENCY_EXIT"
    MANUAL_EXIT = "MANUAL_EXIT"
    EXECUTION_ERROR = "EXECUTION_ERROR"
    LIQUIDATION = "LIQUIDATION"
    UNKNOWN = "UNKNOWN"


@dataclass
class BrainEvent:
    event_type: BrainEventType
    symbol: str = ""
    trade_id: Optional[str] = None
    signal_id: Optional[str] = None
    direction: Optional[str] = None
    quantity: Optional[float] = None
    price: Optional[float] = None
    previous_value: Optional[str] = None
    new_value: Optional[str] = None
    reason_code: Optional[str] = None
    source_component: str = "pro_trader_v10"
    strategy_version: str = "V10"
    execution_mode: str = "TESTNET"
    exchange_timestamp: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: f"EVT-{uuid.uuid4().hex[:12]}")
    timestamp_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["event_type"] = self.event_type.value
        return data
