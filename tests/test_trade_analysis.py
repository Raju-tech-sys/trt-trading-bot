"""Unit tests for Steps 07-10: Event Logger, Trade Autopsy, MFE/MAE, Post-Exit Tracker."""
from datetime import datetime, timedelta, timezone

from brain.events import BrainEvent, BrainEventType, ExitReason
from brain.intelligence.mfe_mae import MFEMAETracker
from brain.intelligence.post_exit_tracker import PostExitTracker
from brain.intelligence.trade_autopsy import TradeAutopsyEngine
from brain.intelligence.trade_event_logger import TradeEventLogger
from brain.memory.database import DatabaseManager
from brain.memory.repository import BrainRepository


def test_event_logger_mfe_mae_autopsy_and_post_exit_recovery(tmp_path):
    db = DatabaseManager(str(tmp_path / "phase4.db"))
    db.init_db()
    repo = BrainRepository(db)

    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    repo.save_signal({
        "signal_id": "SIG-400",
        "symbol": "SOLUSDT",
        "module": "ENGINE_1_SMC",
        "engine": "ENGINE_1_SMC",
        "direction": "LONG",
        "timeframe": "15m",
        "entry_price": 150.0,
        "sl_price": 148.0,
        "tp1_price": 153.6,
        "tp2_price": 157.0,
        "quality_score": 82.0,
        "accepted": True,
        "strategy_version": "V10",
        "config_hash": "h1",
        "execution_mode": "TESTNET",
        "timestamp_utc": now,
    })
    repo.save_trade({
        "trade_id": "TR-400",
        "signal_id": "SIG-400",
        "symbol": "SOLUSDT",
        "module": "ENGINE_1_SMC",
        "direction": "LONG",
        "execution_mode": "TESTNET",
        "strategy_version": "V10",
        "config_hash": "h1",
        "status": "OPEN",
        "expected_entry_price": 150.0,
        "actual_entry_price": 150.0,
        "initial_sl_price": 148.0,
        "current_sl_price": 148.0,
        "tp1_price": 153.6,
        "tp2_price": 157.0,
        "initial_qty": 10.0,
        "remaining_qty": 10.0,
        "leverage": 5,
        "risk_usd": 20.0,
        "opened_at_utc": now,
    })

    # Step 07: Event Logger (defaults missing exit reason to UNKNOWN)
    ev_logger = TradeEventLogger(repo)
    ev_exit = BrainEvent(event_type=BrainEventType.EXIT_COMPLETED, symbol="SOLUSDT", trade_id="TR-400")
    assert ev_logger.handle_event(ev_exit) is True
    assert ev_logger.handle_event(ev_exit) is False  # Idempotent

    # Step 09: MFE & MAE Tracker (Risk = $2.00)
    tracker = MFEMAETracker(repo=repo)
    tracker.start_tracking("TR-400", "LONG", 150.0, 148.0, 10.0, now, atr_at_entry=1.0)
    tracker.update_price("TR-400", high_price=151.6, low_price=149.5, timestamp_utc=now + timedelta(minutes=15))
    tracker.update_price("TR-400", high_price=150.5, low_price=148.0, timestamp_utc=now + timedelta(minutes=30))
    exc = tracker.finalize_trade("TR-400")
    assert exc is not None
    assert exc.mfe_r == 0.8
    assert exc.mae_r == 1.0
    crossed = [c["threshold_r"] for c in exc.thresholds_crossed]
    assert crossed == [0.25, 0.5, 0.75]

    # Step 08: Trade Autopsy
    autopsy = TradeAutopsyEngine().analyze(
        trade={
            "trade_id": "TR-400",
            "signal_id": "SIG-400",
            "symbol": "SOLUSDT",
            "module": "ENGINE_1_SMC",
            "direction": "LONG",
            "expected_entry_price": 150.0,
            "actual_entry_price": 150.0,
            "initial_sl_price": 148.0,
            "tp1_price": 153.6,
            "tp2_price": 157.0,
            "avg_exit_price": 148.0,
            "exit_reason": ExitReason.INITIAL_SL.value,
            "gross_pnl": -20.0,
            "total_fees": 1.2,
            "funding_pnl": 0.0,
            "net_pnl": -21.2,
            "risk_usd": 20.0,
            "opened_at_utc": now,
            "closed_at_utc": now + timedelta(minutes=30),
        },
        events=[],
        fills=[],
        snapshot={"btc_trend": "BEARISH"},
        excursion={"mfe_r": exc.mfe_r, "mae_r": exc.mae_r},
    )
    assert autopsy.status == "RESEARCH_REQUIRED"
    assert autopsy.net_result_r == -1.06
    assert any("BTC BEARISH" in o for o in autopsy.observations)

    # Step 10: Post-Exit Tracker (180m window + restart recovery)
    pe = PostExitTracker(repo=repo, window_minutes=180)
    exit_t = now + timedelta(minutes=30)
    pe.register_exit("TR-400", "SOLUSDT", "LONG", 150.0, 148.0, 153.6, 157.0, exit_t)

    # Simulate restart before 180m window ends
    pe2 = PostExitTracker(repo=repo, window_minutes=180)
    assert pe2.recover_incomplete() == 1
    pe2.update("SOLUSDT", high_price=154.0, low_price=147.8, close_price=153.8, now_utc=exit_t + timedelta(minutes=60))
    res = pe2.update("SOLUSDT", high_price=154.0, low_price=152.0, close_price=153.5, now_utc=exit_t + timedelta(minutes=180))
    assert len(res) == 1
    assert res[0].returned_to_entry is True
    assert res[0].reached_tp1 is True
    assert res[0].reached_tp2 is False
    assert res[0].is_complete is True
