"""Step 09 — MFE & MAE Analysis Engine (fixed initial risk denominator)."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from brain.memory.repository import BrainRepository


R_THRESHOLDS = [0.25, 0.50, 0.75, 1.00, 1.25, 1.50, 2.00, 2.50, 3.00]


@dataclass
class TradeExcursionState:
    trade_id: str
    direction: str
    entry_price: float
    initial_sl_price: float
    qty: float
    atr_at_entry: Optional[float]
    opened_at_utc: datetime
    mfe_price: float
    mae_price: float
    mfe_r: float = 0.0
    mae_r: float = 0.0
    mfe_atr: Optional[float] = None
    mae_atr: Optional[float] = None
    time_to_mfe_sec: int = 0
    time_to_mae_sec: int = 0
    time_to_first_positive_sec: Optional[int] = None
    max_unrealized_profit_usd: float = 0.0
    max_unrealized_loss_usd: float = 0.0
    thresholds_crossed: List[Dict[str, object]] = field(default_factory=list)
    ambiguous_ohlc: bool = False
    is_closed: bool = False


class MFEMAETracker:
    """Tracks Maximum Favorable & Adverse Excursion from actual entry to final exit."""

    def __init__(self, repo: Optional[BrainRepository] = None):
        self.repo = repo
        self._active: Dict[str, TradeExcursionState] = {}

    def start_tracking(
        self,
        trade_id: str,
        direction: str,
        entry_price: float,
        initial_sl_price: float,
        qty: float,
        opened_at_utc: datetime,
        atr_at_entry: Optional[float] = None,
    ) -> TradeExcursionState:
        state = TradeExcursionState(
            trade_id=trade_id,
            direction=direction.upper(),
            entry_price=float(entry_price),
            initial_sl_price=float(initial_sl_price),
            qty=float(qty),
            atr_at_entry=atr_at_entry,
            opened_at_utc=opened_at_utc,
            mfe_price=float(entry_price),
            mae_price=float(entry_price),
        )
        self._active[trade_id] = state
        return state

    def update_price(
        self,
        trade_id: str,
        high_price: float,
        low_price: float,
        timestamp_utc: datetime,
        ambiguous_ohlc: bool = False,
    ) -> Optional[TradeExcursionState]:
        state = self._active.get(trade_id)
        if state is None or state.is_closed:
            return None

        risk_dist = abs(state.entry_price - state.initial_sl_price)
        if risk_dist <= 0:
            return state

        elapsed = max(0, int((timestamp_utc - state.opened_at_utc).total_seconds()))
        if ambiguous_ohlc:
            state.ambiguous_ohlc = True

        if state.direction == "LONG":
            fav_px = max(state.mfe_price, float(high_price))
            adv_px = min(state.mae_price, float(low_price))
            fav_move = fav_px - state.entry_price
            adv_move = state.entry_price - adv_px
        else:
            fav_px = min(state.mfe_price, float(low_price))
            adv_px = max(state.mae_price, float(high_price))
            fav_move = state.entry_price - fav_px
            adv_move = adv_px - state.entry_price

        new_mfe_r = max(0.0, fav_move / risk_dist)
        new_mae_r = max(0.0, adv_move / risk_dist)

        if new_mfe_r > state.mfe_r:
            state.mfe_price = fav_px
            state.mfe_r = round(new_mfe_r, 4)
            state.time_to_mfe_sec = elapsed
            state.max_unrealized_profit_usd = round(fav_move * state.qty, 4)
            if state.time_to_first_positive_sec is None and fav_move > 0:
                state.time_to_first_positive_sec = elapsed

        if new_mae_r > state.mae_r:
            state.mae_price = adv_px
            state.mae_r = round(new_mae_r, 4)
            state.time_to_mae_sec = elapsed
            state.max_unrealized_loss_usd = round(adv_move * state.qty, 4)

        if state.atr_at_entry and state.atr_at_entry > 0:
            state.mfe_atr = round(fav_move / state.atr_at_entry, 4)
            state.mae_atr = round(adv_move / state.atr_at_entry, 4)

        crossed_vals = {item["threshold_r"] for item in state.thresholds_crossed}
        for th in R_THRESHOLDS:
            if state.mfe_r >= th and th not in crossed_vals:
                state.thresholds_crossed.append({
                    "threshold_r": th,
                    "timestamp_utc": timestamp_utc.astimezone(timezone.utc).isoformat(),
                    "elapsed_sec": elapsed,
                })

        return state

    def finalize_trade(self, trade_id: str) -> Optional[TradeExcursionState]:
        state = self._active.get(trade_id)
        if state is None:
            return None
        state.is_closed = True
        if self.repo is not None:
            self.repo.upsert_excursion({
                "trade_id": state.trade_id,
                "mfe_price": state.mfe_price,
                "mae_price": state.mae_price,
                "mfe_r": state.mfe_r,
                "mae_r": state.mae_r,
                "mfe_atr": state.mfe_atr,
                "mae_atr": state.mae_atr,
                "time_to_mfe_sec": state.time_to_mfe_sec,
                "time_to_mae_sec": state.time_to_mae_sec,
                "thresholds_crossed_json": state.thresholds_crossed,
                "ambiguous_ohlc": state.ambiguous_ohlc,
            })
        return state
