"""Idempotent repository layer for AI Brain persistent trade memory."""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import select

from brain.memory.database import DatabaseManager
from brain.memory.models import (
    DetectedMistakeRecord,
    MarketSnapshotRecord,
    OrderFillRecord,
    PostExitObservationRecord,
    SignalRecord,
    StrategyVersionRecord,
    SystemErrorRecord,
    TradeEventRecord,
    TradeExcursionRecord,
    TradeRecord,
)


class BrainRepository:
    """Thread-safe, idempotent CRUD operations over tr_brain.db."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def save_strategy_version(
        self,
        strategy_version: str,
        config_hash: str,
        parameters: Dict[str, Any],
        description: str = "",
    ) -> StrategyVersionRecord:
        with self.db.session_scope() as s:
            stmt = select(StrategyVersionRecord).where(
                StrategyVersionRecord.strategy_version == strategy_version,
                StrategyVersionRecord.config_hash == config_hash,
            )
            existing = s.execute(stmt).scalar_one_or_none()
            if existing:
                return existing
            rec = StrategyVersionRecord(
                strategy_version=strategy_version,
                config_hash=config_hash,
                description=description,
                parameters_json=parameters,
            )
            s.add(rec)
            return rec

    def save_signal(self, data: Dict[str, Any]) -> bool:
        """Insert signal idempotently; returns True if inserted, False if duplicate."""
        with self.db.session_scope() as s:
            stmt = select(SignalRecord).where(SignalRecord.signal_id == data["signal_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(SignalRecord(**data))
            return True

    def save_trade(self, data: Dict[str, Any]) -> bool:
        """Insert trade idempotently; returns True if inserted, False if duplicate."""
        with self.db.session_scope() as s:
            stmt = select(TradeRecord).where(TradeRecord.trade_id == data["trade_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(TradeRecord(**data))
            return True

    def update_trade_close(
        self,
        trade_id: str,
        avg_exit_price: float,
        exit_reason: str,
        gross_pnl: float,
        total_fees: float,
        funding_pnl: float,
        net_pnl: float,
        net_result_r: float,
        closed_at_utc: Optional[datetime] = None,
    ) -> None:
        with self.db.session_scope() as s:
            stmt = select(TradeRecord).where(TradeRecord.trade_id == trade_id)
            rec = s.execute(stmt).scalar_one()
            rec.status = "CLOSED"
            rec.remaining_qty = 0.0
            rec.avg_exit_price = avg_exit_price
            rec.exit_reason = exit_reason
            rec.gross_pnl = gross_pnl
            rec.total_fees = total_fees
            rec.funding_pnl = funding_pnl
            rec.net_pnl = net_pnl
            rec.net_result_r = net_result_r
            rec.closed_at_utc = closed_at_utc or datetime.now(timezone.utc)

    def save_order_fill(self, data: Dict[str, Any]) -> bool:
        """Insert order fill idempotently (supports multiple partial fills)."""
        with self.db.session_scope() as s:
            stmt = select(OrderFillRecord).where(OrderFillRecord.fill_id == data["fill_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(OrderFillRecord(**data))
            return True

    def get_fills_for_trade(self, trade_id: str) -> List[OrderFillRecord]:
        with self.db.session_scope() as s:
            stmt = (
                select(OrderFillRecord)
                .where(OrderFillRecord.trade_id == trade_id)
                .order_by(OrderFillRecord.filled_at_utc.asc())
            )
            return list(s.execute(stmt).scalars().all())

    def save_trade_event(self, data: Dict[str, Any]) -> bool:
        with self.db.session_scope() as s:
            stmt = select(TradeEventRecord).where(TradeEventRecord.event_id == data["event_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(TradeEventRecord(**data))
            return True

    def save_market_snapshot(self, data: Dict[str, Any]) -> bool:
        with self.db.session_scope() as s:
            stmt = select(MarketSnapshotRecord).where(MarketSnapshotRecord.snapshot_id == data["snapshot_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(MarketSnapshotRecord(**data))
            return True

    def upsert_excursion(self, data: Dict[str, Any]) -> None:
        with self.db.session_scope() as s:
            stmt = select(TradeExcursionRecord).where(TradeExcursionRecord.trade_id == data["trade_id"])
            existing = s.execute(stmt).scalar_one_or_none()
            if existing is None:
                s.add(TradeExcursionRecord(**data))
            else:
                for k, v in data.items():
                    if k != "trade_id":
                        setattr(existing, k, v)
                existing.updated_at_utc = datetime.now(timezone.utc)

    def upsert_post_exit_observation(self, data: Dict[str, Any]) -> None:
        with self.db.session_scope() as s:
            stmt = select(PostExitObservationRecord).where(PostExitObservationRecord.trade_id == data["trade_id"])
            existing = s.execute(stmt).scalar_one_or_none()
            if existing is None:
                s.add(PostExitObservationRecord(**data))
            else:
                for k, v in data.items():
                    if k != "trade_id":
                        setattr(existing, k, v)
                existing.updated_at_utc = datetime.now(timezone.utc)

    def get_incomplete_post_exit_observations(self) -> List[PostExitObservationRecord]:
        with self.db.session_scope() as s:
            stmt = select(PostExitObservationRecord).where(PostExitObservationRecord.is_complete.is_(False))
            return list(s.execute(stmt).scalars().all())

    def save_detected_mistake(self, data: Dict[str, Any]) -> bool:
        with self.db.session_scope() as s:
            stmt = select(DetectedMistakeRecord).where(DetectedMistakeRecord.finding_id == data["finding_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(DetectedMistakeRecord(**data))
            return True

    def save_system_error(self, data: Dict[str, Any]) -> bool:
        with self.db.session_scope() as s:
            stmt = select(SystemErrorRecord).where(SystemErrorRecord.error_id == data["error_id"])
            if s.execute(stmt).scalar_one_or_none() is not None:
                return False
            s.add(SystemErrorRecord(**data))
            return True

    def get_trade(self, trade_id: str) -> Optional[TradeRecord]:
        with self.db.session_scope() as s:
            stmt = select(TradeRecord).where(TradeRecord.trade_id == trade_id)
            return s.execute(stmt).scalar_one_or_none()
