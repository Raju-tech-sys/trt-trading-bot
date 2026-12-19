"""Unit tests for Step 05 MarketSnapshotCollector and Step 06 FeatureEngine."""
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

from brain.intelligence.feature_engine import FEATURE_NAMES, FeatureEngine
from brain.intelligence.market_snapshot import MarketSnapshotCollector
from brain.memory.database import DatabaseManager
from brain.memory.repository import BrainRepository


def _make_ohlcv(n: int = 40, base_price: float = 150.0, end_utc: datetime = None) -> pd.DataFrame:
    end = end_utc or datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    rows = []
    p = base_price
    for i in range(n):
        t_open = end - timedelta(minutes=15 * (n - i))
        t_close = t_open + timedelta(minutes=15)
        o = p
        c = p + 0.35
        h = c + 0.25
        l = o - 0.15
        rows.append({
            "open_time": t_open,
            "close_time": t_close,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": 1000.0 + i * 10.0,
        })
        p = c
    return pd.DataFrame(rows)


def test_snapshot_excludes_unclosed_candles_and_persists_rejected_signal(tmp_path):
    db = DatabaseManager(str(tmp_path / "snap.db"))
    db.init_db()
    repo = BrainRepository(db)
    collector = MarketSnapshotCollector(repo=repo)

    as_of = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    df = _make_ohlcv(30, end_utc=as_of)
    # Inject a future unclosed candle with extreme price spike
    future_row = {
        "open_time": as_of,
        "close_time": as_of + timedelta(minutes=15),
        "open": 999.0,
        "high": 1050.0,
        "low": 990.0,
        "close": 1040.0,
        "volume": 999999.0,
    }
    df_with_unclosed = pd.concat([df, pd.DataFrame([future_row])], ignore_index=True)

    snap = collector.capture(
        signal_id="SIG-REJECT-01",
        symbol="SOLUSDT",
        module="ENGINE_1_SMC",
        direction="LONG",
        entry_price=160.0,
        sl_price=158.0,
        accepted=False,
        rejection_reason="WATCH_ONLY_SCORE_70_BELOW_75",
        df_15m=df_with_unclosed,
        btc_trend="BULLISH",
        regime="STRONG_TREND",
        as_of_utc=as_of,
    )

    assert snap.close_price < 200.0  # Unclosed 1040.0 spike was excluded
    assert snap.accepted is False
    assert "ema200" in snap.missing_fields  # Only 30 bars -> ema200 marked missing, not invented


def test_feature_engine_computes_24_valid_features_and_handles_zero_denominators():
    as_of = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    df_15m = _make_ohlcv(40, end_utc=as_of)
    df_1h = _make_ohlcv(30, end_utc=as_of)
    collector = MarketSnapshotCollector(repo=None)

    snap_long = collector.capture(
        signal_id="SIG-L1",
        symbol="SOLUSDT",
        module="ENGINE_1_SMC",
        direction="LONG",
        entry_price=164.0,
        sl_price=162.0,
        tp1_price=167.6,
        accepted=True,
        df_15m=df_15m,
        df_1h=df_1h,
        btc_trend="BULLISH",
        funding_rate=0.0001,
        regime="STRONG_TREND",
        as_of_utc=as_of,
    )

    fe = FeatureEngine()
    fv = fe.compute(snap_long, entry_price=164.0, sl_price=162.0, tp1_price=167.6)
    assert fv.feature_version == "v1.0.0"
    assert set(fv.features.keys()) == set(FEATURE_NAMES)
    assert len(fv.features) == 24
    assert fv.features["available_rr"] == 1.8
    assert fv.features["btc_alignment"] == 1.0
    assert fv.features["trend_alignment"] == 1.0
    for val in fv.features.values():
        if val is not None:
            assert not np.isnan(val) and not np.isinf(val)

    # Zero SL distance must not raise ZeroDivisionError
    fv_zero = fe.compute(snap_long, entry_price=164.0, sl_price=164.0, tp1_price=167.6)
    assert fv_zero.features["available_rr"] is None
    assert fv_zero.missing_indicators["missing_available_rr"] == 1
