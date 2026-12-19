"""Step 08 — Automatic Trade Autopsy Engine (post-close forensic JSON report)."""
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from brain.events import BrainEventType, ExitReason


@dataclass
class TradeAutopsyReport:
    trade_id: str
    signal_id: str
    symbol: str
    module: str
    direction: str
    expected_entry: float
    actual_entry: float
    entry_delay_sec: Optional[float]
    entry_slippage_pct: float
    initial_sl: float
    tp1_price: Optional[float]
    tp2_price: Optional[float]
    avg_exit_price: float
    exit_reason: str
    holding_duration_sec: Optional[float]
    sl_modifications_count: int
    breakeven_activated: bool
    partial_exits_count: int
    gross_pnl: float
    total_fees: float
    funding_pnl: float
    net_pnl: float
    net_result_r: float
    mfe_r: Optional[float] = None
    mae_r: Optional[float] = None
    rule_violations: List[str] = field(default_factory=list)
    execution_inconsistencies: List[str] = field(default_factory=list)
    observations: List[str] = field(default_factory=list)
    status: str = "ANALYZED"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class TradeAutopsyEngine:
    """Generates structured forensic autopsy reports after a trade closes."""

    def analyze(
        self,
        trade: Dict[str, Any],
        events: List[Dict[str, Any]],
        fills: List[Dict[str, Any]],
        snapshot: Optional[Dict[str, Any]] = None,
        excursion: Optional[Dict[str, Any]] = None,
    ) -> TradeAutopsyReport:
        expected_entry = float(trade.get("expected_entry_price") or trade.get("actual_entry_price") or 0.0)
        actual_entry = float(trade.get("actual_entry_price") or expected_entry)
        initial_sl = float(trade.get("initial_sl_price") or 0.0)
        direction = str(trade.get("direction", "LONG")).upper()

        if expected_entry > 0:
            raw_slip = (actual_entry - expected_entry) / expected_entry * 100.0
            slippage_pct = round(raw_slip if direction == "LONG" else -raw_slip, 4)
        else:
            slippage_pct = 0.0

        opened_at: Optional[datetime] = trade.get("opened_at_utc")
        closed_at: Optional[datetime] = trade.get("closed_at_utc")
        holding_sec = (
            round((closed_at - opened_at).total_seconds(), 2)
            if (isinstance(opened_at, datetime) and isinstance(closed_at, datetime))
            else None
        )

        # Entry delay from SIGNAL_GENERATED to ENTRY_ORDER_FILLED
        sig_ts = None
        fill_ts = None
        sl_mods = 0
        be_activated = False
        sl_failed = False
        for ev in events:
            et = ev.get("event_type")
            ts = ev.get("timestamp_utc")
            if et == BrainEventType.SIGNAL_GENERATED.value and sig_ts is None:
                sig_ts = ts
            elif et == BrainEventType.ENTRY_ORDER_FILLED.value and fill_ts is None:
                fill_ts = ts
            elif et == BrainEventType.STOP_LOSS_MODIFIED.value:
                sl_mods += 1
            elif et == BrainEventType.BREAKEVEN_ACTIVATED.value:
                be_activated = True
            elif et == BrainEventType.SL_ORDER_FAILED.value:
                sl_failed = True

        entry_delay = (
            round((fill_ts - sig_ts).total_seconds(), 2)
            if (isinstance(sig_ts, datetime) and isinstance(fill_ts, datetime))
            else None
        )

        partial_exits = sum(
            1 for f in fills if f.get("fill_role") in ("TP1", "TP2", "EXIT") and f.get("is_partial")
        )

        gross_pnl = float(trade.get("gross_pnl") or 0.0)
        total_fees = float(trade.get("total_fees") or 0.0)
        funding_pnl = float(trade.get("funding_pnl") or 0.0)
        net_pnl = float(trade.get("net_pnl") if trade.get("net_pnl") is not None else (gross_pnl - total_fees + funding_pnl))

        risk_usd = float(trade.get("risk_usd") or 0.0)
        if trade.get("net_result_r") is not None:
            net_r = float(trade["net_result_r"])
        elif risk_usd > 0:
            net_r = round(net_pnl / risk_usd, 3)
        else:
            net_r = 0.0

        exit_reason = str(trade.get("exit_reason") or ExitReason.UNKNOWN.value)
        rule_violations: List[str] = []
        inconsistencies: List[str] = []
        observations: List[str] = []

        if sl_failed:
            inconsistencies.append("SL_ORDER_FAILED detected during trade lifecycle.")
        if abs(slippage_pct) > 0.25:
            inconsistencies.append(f"High entry slippage: {slippage_pct:+.3f}%.")
        if exit_reason == ExitReason.UNKNOWN.value:
            inconsistencies.append("Exit reason is UNKNOWN — investigation required.")
        if be_activated and not any(f.get("fill_role") == "TP1" for f in fills):
            observations.append("Breakeven activated before TP1 fill.")
        if snapshot and snapshot.get("btc_trend") and (
            (direction == "LONG" and snapshot["btc_trend"] == "BEARISH")
            or (direction == "SHORT" and snapshot["btc_trend"] == "BULLISH")
        ):
            observations.append(f"Entered {direction} against BTC {snapshot['btc_trend']} trend.")
        if total_fees > 0 and risk_usd > 0 and (total_fees / risk_usd) > 0.20:
            observations.append(f"Transaction cost consumed {total_fees / risk_usd * 100:.1f}% of 1R risk.")

        mfe_r = excursion.get("mfe_r") if excursion else None
        mae_r = excursion.get("mae_r") if excursion else None
        if mfe_r is not None and mfe_r >= 1.0 and net_r <= 0:
            observations.append(f"Trade reached +{mfe_r:.2f}R MFE before closing at {net_r:+.2f}R.")

        status = "INVESTIGATION_REQUIRED" if (inconsistencies or rule_violations) else (
            "RESEARCH_REQUIRED" if net_pnl < 0 else "OK"
        )

        return TradeAutopsyReport(
            trade_id=str(trade.get("trade_id", "")),
            signal_id=str(trade.get("signal_id", "")),
            symbol=str(trade.get("symbol", "")),
            module=str(trade.get("module", "")),
            direction=direction,
            expected_entry=expected_entry,
            actual_entry=actual_entry,
            entry_delay_sec=entry_delay,
            entry_slippage_pct=slippage_pct,
            initial_sl=initial_sl,
            tp1_price=trade.get("tp1_price"),
            tp2_price=trade.get("tp2_price"),
            avg_exit_price=float(trade.get("avg_exit_price") or 0.0),
            exit_reason=exit_reason,
            holding_duration_sec=holding_sec,
            sl_modifications_count=sl_mods,
            breakeven_activated=be_activated,
            partial_exits_count=partial_exits,
            gross_pnl=round(gross_pnl, 4),
            total_fees=round(total_fees, 4),
            funding_pnl=round(funding_pnl, 4),
            net_pnl=round(net_pnl, 4),
            net_result_r=round(net_r, 3),
            mfe_r=mfe_r,
            mae_r=mae_r,
            rule_violations=rule_violations,
            execution_inconsistencies=inconsistencies,
            observations=observations,
            status=status,
        )
