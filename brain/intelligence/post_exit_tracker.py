"""Step 10 — Post-Exit Market Tracker (180-minute observation window)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from brain.memory.repository import BrainRepository


CHECKPOINT_MINUTES = [15, 30, 60, 120, 180]


@dataclass
class PostExitWatch:
    trade_id: str
    symbol: str
    direction: str
    original_entry: float
    original_sl: float
    original_tp1: Optional[float]
    original_tp2: Optional[float]
    exit_time_utc: datetime
    observe_until_utc: datetime
    is_complete: bool = False
    returned_to_entry: bool = False
    reached_tp1: bool = False
    reached_tp2: bool = False
    time_to_recover_sec: Optional[int] = None
    post_exit_mfe_r: float = 0.0
    post_exit_mae_r: float = 0.0
    checkpoints: Dict[str, Dict[str, Any]] = field(default_factory=dict)


class PostExitTracker:
    """Observes market movement for 180 minutes after trade exit & persists across restarts."""

    def __init__(self, repo: Optional[BrainRepository] = None, window_minutes: int = 180):
        self.repo = repo
        self.window_minutes = window_minutes
        self._watches: Dict[str, PostExitWatch] = {}

    def recover_incomplete(self) -> int:
        """Reload incomplete post-exit watches from SQLite after application restart."""
        if self.repo is None:
            return 0
        rows = self.repo.get_incomplete_post_exit_observations()
        count = 0
        for r in rows:
            exit_t = r.exit_time_utc.replace(tzinfo=timezone.utc) if r.exit_time_utc.tzinfo is None else r.exit_time_utc
            until_t = r.observe_until_utc.replace(tzinfo=timezone.utc) if r.observe_until_utc.tzinfo is None else r.observe_until_utc
            self._watches[r.trade_id] = PostExitWatch(
                trade_id=r.trade_id,
                symbol=r.symbol,
                direction=r.direction,
                original_entry=r.original_entry,
                original_sl=r.original_sl,
                original_tp1=r.original_tp1,
                original_tp2=r.original_tp2,
                exit_time_utc=exit_t,
                observe_until_utc=until_t,
                is_complete=bool(r.is_complete),
                returned_to_entry=bool(r.returned_to_entry),
                reached_tp1=bool(r.reached_tp1),
                reached_tp2=bool(r.reached_tp2),
                time_to_recover_sec=r.time_to_recover_sec,
                post_exit_mfe_r=float(r.post_exit_mfe_r or 0.0),
                post_exit_mae_r=float(r.post_exit_mae_r or 0.0),
                checkpoints=dict(r.checkpoints_json or {}),
            )
            count += 1
        return count

    def register_exit(
        self,
        trade_id: str,
        symbol: str,
        direction: str,
        original_entry: float,
        original_sl: float,
        original_tp1: Optional[float],
        original_tp2: Optional[float],
        exit_time_utc: datetime,
    ) -> PostExitWatch:
        until = exit_time_utc + timedelta(minutes=self.window_minutes)
        watch = PostExitWatch(
            trade_id=trade_id,
            symbol=symbol,
            direction=direction.upper(),
            original_entry=float(original_entry),
            original_sl=float(original_sl),
            original_tp1=float(original_tp1) if original_tp1 is not None else None,
            original_tp2=float(original_tp2) if original_tp2 is not None else None,
            exit_time_utc=exit_time_utc,
            observe_until_utc=until,
        )
        self._watches[trade_id] = watch
        self._persist(watch)
        return watch

    def update(
        self,
        symbol: str,
        high_price: float,
        low_price: float,
        close_price: float,
        now_utc: datetime,
    ) -> List[PostExitWatch]:
        updated: List[PostExitWatch] = []
        for watch in list(self._watches.values()):
            if watch.is_complete or watch.symbol != symbol:
                continue
            if now_utc < watch.exit_time_utc:
                continue

            risk_dist = abs(watch.original_entry - watch.original_sl)
            elapsed_sec = int((now_utc - watch.exit_time_utc).total_seconds())
            elapsed_min = elapsed_sec / 60.0

            if watch.direction == "LONG":
                if high_price >= watch.original_entry and not watch.returned_to_entry:
                    watch.returned_to_entry = True
                    watch.time_to_recover_sec = elapsed_sec
                if watch.original_tp1 is not None and high_price >= watch.original_tp1:
                    watch.reached_tp1 = True
                if watch.original_tp2 is not None and high_price >= watch.original_tp2:
                    watch.reached_tp2 = True
                if risk_dist > 0:
                    watch.post_exit_mfe_r = round(max(watch.post_exit_mfe_r, (high_price - watch.original_entry) / risk_dist), 4)
                    watch.post_exit_mae_r = round(max(watch.post_exit_mae_r, (watch.original_entry - low_price) / risk_dist), 4)
            else:
                if low_price <= watch.original_entry and not watch.returned_to_entry:
                    watch.returned_to_entry = True
                    watch.time_to_recover_sec = elapsed_sec
                if watch.original_tp1 is not None and low_price <= watch.original_tp1:
                    watch.reached_tp1 = True
                if watch.original_tp2 is not None and low_price <= watch.original_tp2:
                    watch.reached_tp2 = True
                if risk_dist > 0:
                    watch.post_exit_mfe_r = round(max(watch.post_exit_mfe_r, (watch.original_entry - low_price) / risk_dist), 4)
                    watch.post_exit_mae_r = round(max(watch.post_exit_mae_r, (high_price - watch.original_entry) / risk_dist), 4)

            for cp in CHECKPOINT_MINUTES:
                key = f"{cp}m"
                if elapsed_min >= cp and key not in watch.checkpoints:
                    watch.checkpoints[key] = {
                        "price": close_price,
                        "returned_to_entry": watch.returned_to_entry,
                        "reached_tp1": watch.reached_tp1,
                        "reached_tp2": watch.reached_tp2,
                    }

            if now_utc >= watch.observe_until_utc:
                watch.is_complete = True

            self._persist(watch)
            updated.append(watch)
        return updated

    def _persist(self, w: PostExitWatch) -> None:
        if self.repo is None:
            return
        self.repo.upsert_post_exit_observation({
            "trade_id": w.trade_id,
            "symbol": w.symbol,
            "direction": w.direction,
            "original_entry": w.original_entry,
            "original_sl": w.original_sl,
            "original_tp1": w.original_tp1,
            "original_tp2": w.original_tp2,
            "exit_time_utc": w.exit_time_utc,
            "observe_until_utc": w.observe_until_utc,
            "is_complete": w.is_complete,
            "returned_to_entry": w.returned_to_entry,
            "reached_tp1": w.reached_tp1,
            "reached_tp2": w.reached_tp2,
            "time_to_recover_sec": w.time_to_recover_sec,
            "post_exit_mfe_r": w.post_exit_mfe_r,
            "post_exit_mae_r": w.post_exit_mae_r,
            "checkpoints_json": w.checkpoints,
        })
