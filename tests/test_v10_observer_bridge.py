"""Integration tests for V10BrainObserverBridge (non-blocking OBSERVER mode)."""
from datetime import datetime, timedelta, timezone
import pandas as pd
from sqlalchemy import select

from brain.events import BrainEventType
from brain.memory.models import (
    DetectedMistakeRecord,
    MarketSnapshotRecord,
    PostExitObservationRecord,
    SignalRecord,
    TradeEventRecord,
    TradeExcursionRecord,
    TradeRecord,
)
from brain.observer_bridge import V10BrainObserverBridge
from v10_engines import CandidateSignal
from v10_regime import RegimeAssessment


class _DummyClient:
    def fetch_klines(self, symbol: str, interval: str, limit: int = 60, cache_ttl: float = 30.0):
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        rows = []
        p = 150.0
        for i in range(40):
            t_open = now - timedelta(minutes=15 * (40 - i))
            rows.append({
                "open_time": t_open,
                "close_time": t_open + timedelta(minutes=15),
                "open": p,
                "high": p + 0.6,
                "low": p - 0.3,
                "close": p + 0.2,
                "volume": 1000.0 + i * 20.0,
            })
            p += 0.2
        return pd.DataFrame(rows)


def test_v10_observer_bridge_records_full_lifecycle(tmp_path):
    db_path = str(tmp_path / "v10_obs.db")
    bridge = V10BrainObserverBridge(db_path=db_path)
    client = _DummyClient()
    regime = RegimeAssessment(
        regime="STRONG_TREND",
        btc_trend="BULLISH",
        adx_14=30.0,
        atr_pct=0.8,
        atr_percentile=55.0,
        allow_engine1=True,
        allow_engine2=True,
        risk_multiplier=1.0,
        reason="Test trend",
    )

    sig_acc = CandidateSignal(
        signal_id="SOLUSDT_LONG_ENGINE_1_SMC_100",
        symbol="SOLUSDT",
        direction="LONG",
        engine="ENGINE_1_SMC",
        module="ENGINE 1 (SMC PULLBACK REVERSAL)",
        entry_price=158.0,
        current_price=158.0,
        sl_price=156.0,
        tp1_price=161.6,
        tp2_price=165.0,
        target_move_pct=4.43,
        sl_dist_pct=1.27,
        rr_ratio=3.5,
        quality_score=86,
        quality_grade="A+",
    )
    sig_rej = CandidateSignal(
        signal_id="INJUSDT_SHORT_ENGINE_2_BREAKOUT_100",
        symbol="INJUSDT",
        direction="SHORT",
        engine="ENGINE_2_BREAKOUT",
        module="ENGINE 2 (INSTITUTIONAL BREAKOUT)",
        entry_price=25.0,
        current_price=25.0,
        sl_price=25.5,
        tp1_price=24.1,
        tp2_price=23.25,
        target_move_pct=7.0,
        sl_dist_pct=2.0,
        rr_ratio=3.5,
        quality_score=65,
        quality_grade="WATCH",
    )

    try:
        bridge.on_signals_evaluated(
            all_candidates=[sig_acc, sig_rej],
            approved=[sig_acc],
            rejected=[{"signal_id": sig_rej.signal_id, "reason": "WATCH_ONLY_SCORE_65_BELOW_75"}],
            regime=regime,
            equity=5000.0,
            open_count=0,
            client=client,
            cfg={"leverage": 5, "margin_type": "CROSSED"},
        )
        bridge.on_trade_executed(
            sig=sig_acc,
            equity=5000.0,
            risk_pct=0.75,
            risk_usd=37.5,
            qty=16.8,
            cfg={"leverage": 5, "margin_type": "CROSSED"},
            entry_res={"orderId": 1001, "avgPrice": "158.10"},
            sl_res={"algoId": 2001},
            tp1_res={"orderId": 3001},
            tp2_res={"orderId": 3002},
        )
        bridge.on_cycle_start([{"symbol": "SOLUSDT", "positionAmt": "16.8", "markPrice": "159.5"}], client)
        bridge.on_sl_modified("SOLUSDT", BrainEventType.BREAKEVEN_ACTIVATED, 156.0, 158.34, 0.89)
        # Position disappears -> closed trade finalized
        bridge.on_cycle_start([], client)
        bridge.controller.event_queue.flush()

        with bridge.db.session_scope() as s:
            assert len(s.execute(select(SignalRecord)).scalars().all()) == 2
            assert len(s.execute(select(MarketSnapshotRecord)).scalars().all()) == 2
            assert len(s.execute(select(TradeRecord)).scalars().all()) == 1
            assert len(s.execute(select(TradeEventRecord)).scalars().all()) >= 4
            assert len(s.execute(select(TradeExcursionRecord)).scalars().all()) == 1
            assert len(s.execute(select(PostExitObservationRecord)).scalars().all()) == 1
            assert len(s.execute(select(DetectedMistakeRecord)).scalars().all()) >= 1
    finally:
        bridge.stop()


def test_sync_binance_trades_populates_reports(tmp_path):
    db_path = str(tmp_path / "sync.db")
    bridge = V10BrainObserverBridge(db_path=db_path)
    try:
        user_trades = [
            {"id": 1, "symbol": "BTCUSDT", "side": "BUY", "qty": "0.05", "price": "44000", "realizedPnl": "0", "commission": "0.5", "time": 1797400000000},
            {"id": 2, "symbol": "BTCUSDT", "side": "SELL", "qty": "0.05", "price": "44600", "realizedPnl": "30.0", "commission": "0.5", "maker": True, "time": 1797403600000},
        ]
        open_pos = [{"symbol": "ETHUSDT", "positionAmt": "0.5", "entryPrice": "2500", "leverage": "5"}]
        synced = bridge.sync_binance_trades(user_trades, open_pos, execution_mode="TESTNET")
        assert synced == 2
        # Idempotent second run
        assert bridge.sync_binance_trades(user_trades, open_pos, execution_mode="TESTNET") == 0
    finally:
        bridge.stop()
