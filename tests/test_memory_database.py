"""Database integrity tests for Step 04 Persistent Trade Memory."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import inspect

from brain.memory.database import DatabaseManager
from brain.memory.repository import BrainRepository


EXPECTED_TABLES = {
    "signals",
    "trades",
    "trade_events",
    "order_fills",
    "market_snapshots",
    "trade_excursions",
    "post_exit_observations",
    "detected_mistakes",
    "model_predictions",
    "model_registry",
    "strategy_versions",
    "research_experiments",
    "performance_metrics",
    "system_errors",
}


def test_resolve_database_url_prefers_cloud_postgres(monkeypatch):
    from brain.memory.database import resolve_database_url

    monkeypatch.setenv("BRAIN_DATABASE_URL", "postgres://user:pass@ep-cool.neon.tech/tr_brain?sslmode=require")
    url, backend = resolve_database_url("database/tr_brain.db")
    assert url.startswith("postgresql://user:pass@ep-cool.neon.tech/tr_brain")
    assert backend == "CLOUD_POSTGRES"

    monkeypatch.delenv("BRAIN_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url2, backend2 = resolve_database_url(":memory:")
    assert url2 == "sqlite:///:memory:"
    assert backend2 == "MEMORY_SQLITE"


def test_all_14_tables_created(tmp_path):
    db_file = tmp_path / "tr_brain.db"
    db = DatabaseManager(str(db_file))
    db.init_db()

    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    assert EXPECTED_TABLES.issubset(tables)
    assert "schema_migrations" in tables


def test_duplicate_prevention_partial_fills_and_restart_recovery(tmp_path):
    db_file = tmp_path / "tr_brain.db"
    db = DatabaseManager(str(db_file))
    db.init_db()
    repo = BrainRepository(db)

    now = datetime.now(timezone.utc)
    sig_payload = {
        "signal_id": "SIG-0001",
        "symbol": "SOLUSDT",
        "module": "ENGINE_1_SMC",
        "engine": "ENGINE_1_SMC",
        "direction": "LONG",
        "timeframe": "15m",
        "entry_price": 150.0,
        "sl_price": 148.5,
        "tp1_price": 152.7,
        "tp2_price": 155.25,
        "quality_score": 85.0,
        "accepted": True,
        "strategy_version": "V10",
        "config_hash": "abc123",
        "execution_mode": "TESTNET",
        "timestamp_utc": now,
    }
    assert repo.save_signal(sig_payload) is True
    assert repo.save_signal(sig_payload) is False  # Duplicate blocked

    trade_payload = {
        "trade_id": "TR-0001",
        "signal_id": "SIG-0001",
        "symbol": "SOLUSDT",
        "module": "ENGINE_1_SMC",
        "direction": "LONG",
        "execution_mode": "TESTNET",
        "strategy_version": "V10",
        "config_hash": "abc123",
        "status": "OPEN",
        "expected_entry_price": 150.0,
        "actual_entry_price": 150.1,
        "initial_sl_price": 148.5,
        "current_sl_price": 148.5,
        "tp1_price": 152.7,
        "tp2_price": 155.25,
        "initial_qty": 10.0,
        "remaining_qty": 10.0,
        "leverage": 5,
        "risk_usd": 15.0,
        "opened_at_utc": now,
    }
    assert repo.save_trade(trade_payload) is True
    assert repo.save_trade(trade_payload) is False  # Duplicate blocked

    # Partial fills (TP1 50%, TP2 30%)
    fill1 = {
        "fill_id": "FILL-1",
        "trade_id": "TR-0001",
        "exchange_order_id": "1001",
        "symbol": "SOLUSDT",
        "side": "SELL",
        "fill_role": "TP1",
        "is_partial": True,
        "qty": 5.0,
        "price": 152.7,
        "commission": 0.30,
        "realized_pnl": 13.0,
        "filled_at_utc": now + timedelta(minutes=20),
    }
    fill2 = {
        "fill_id": "FILL-2",
        "trade_id": "TR-0001",
        "exchange_order_id": "1002",
        "symbol": "SOLUSDT",
        "side": "SELL",
        "fill_role": "TP2",
        "is_partial": True,
        "qty": 3.0,
        "price": 155.25,
        "commission": 0.18,
        "realized_pnl": 15.45,
        "filled_at_utc": now + timedelta(minutes=45),
    }
    assert repo.save_order_fill(fill1) is True
    assert repo.save_order_fill(fill2) is True
    assert repo.save_order_fill(fill1) is False

    # Incomplete post-exit observation persists across restart
    repo.upsert_post_exit_observation({
        "trade_id": "TR-0001",
        "symbol": "SOLUSDT",
        "direction": "LONG",
        "original_entry": 150.1,
        "original_sl": 148.5,
        "original_tp1": 152.7,
        "original_tp2": 155.25,
        "exit_time_utc": now + timedelta(minutes=50),
        "observe_until_utc": now + timedelta(minutes=230),
        "is_complete": False,
    })

    # Simulate restart with fresh DatabaseManager & Repository
    db2 = DatabaseManager(str(db_file))
    repo2 = BrainRepository(db2)
    recovered_trade = repo2.get_trade("TR-0001")
    assert recovered_trade is not None
    assert recovered_trade.signal_id == "SIG-0001"
    assert len(repo2.get_fills_for_trade("TR-0001")) == 2
    incomplete = repo2.get_incomplete_post_exit_observations()
    assert len(incomplete) == 1
    assert incomplete[0].trade_id == "TR-0001"
