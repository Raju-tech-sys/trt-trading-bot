"""Step 13 — Outcome Label Generator with explicit label-known timestamps."""
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, Optional


@dataclass
class TradeLabel:
    signal_id: str
    trade_id: str
    source_type: str  # EXECUTED | REJECTED | COUNTERFACTUAL
    label_net_profitable: int
    label_tp1_reached: int
    label_tp2_reached: int
    label_initial_sl_hit: int
    label_net_pnl: float
    label_net_r: float
    label_mfe_r: Optional[float]
    label_mae_r: Optional[float]
    entry_time_utc: str
    label_known_at_utc: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class LabelGenerator:
    """Generates supervised ML targets strictly from completed trade outcomes."""

    def generate(
        self,
        signal_id: str,
        trade_id: str,
        source_type: str,
        net_pnl: float,
        net_r: float,
        exit_reason: str,
        tp1_hit: bool,
        tp2_hit: bool,
        entry_time_utc: datetime,
        exit_time_utc: datetime,
        mfe_r: Optional[float] = None,
        mae_r: Optional[float] = None,
    ) -> TradeLabel:
        return TradeLabel(
            signal_id=signal_id,
            trade_id=trade_id,
            source_type=source_type,
            label_net_profitable=1 if net_pnl > 0 else 0,
            label_tp1_reached=1 if tp1_hit else 0,
            label_tp2_reached=1 if tp2_hit else 0,
            label_initial_sl_hit=1 if exit_reason == "INITIAL_SL" else 0,
            label_net_pnl=round(float(net_pnl), 4),
            label_net_r=round(float(net_r), 4),
            label_mfe_r=round(float(mfe_r), 4) if mfe_r is not None else None,
            label_mae_r=round(float(mae_r), 4) if mae_r is not None else None,
            entry_time_utc=entry_time_utc.isoformat(),
            label_known_at_utc=exit_time_utc.isoformat(),
        )
