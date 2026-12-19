"""Step 05 — Point-in-time Market Snapshot Collector (zero look-ahead bias)."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, List, Optional
import uuid
import numpy as np
import pandas as pd

from brain.memory.repository import BrainRepository


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if np.isnan(f) or np.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _compute_snapshot_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute EMA20/50/200, RSI14, ATR14, ADX14, and Bollinger Bands(20, 2) on closed bars."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    close = out["close"].astype(float)
    high = out["high"].astype(float)
    low = out["low"].astype(float)

    out["ema_20"] = close.ewm(span=20, adjust=False).mean()
    out["ema_50"] = close.ewm(span=50, adjust=False).mean()
    out["ema_200"] = close.ewm(span=200, adjust=False).mean() if len(out) >= 200 else np.nan

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi_14"] = (100 - (100 / (1 + rs))).fillna(50.0)

    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    out["atr_14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()

    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_safe = out["atr_14"].replace(0, np.nan)
    plus_di = 100 * pd.Series(plus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    minus_di = 100 * pd.Series(minus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)).fillna(0.0)
    out["adx_14"] = dx.ewm(alpha=1 / 14, adjust=False).mean().fillna(20.0)

    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    out["bb_middle"] = sma20
    out["bb_upper"] = sma20 + 2.0 * std20
    out["bb_lower"] = sma20 - 2.0 * std20
    return out


def _filter_closed_candles(df: pd.DataFrame, as_of_utc: datetime) -> pd.DataFrame:
    """Drop any unclosed bar whose close_time > as_of_utc to prevent look-ahead bias."""
    if df is None or df.empty:
        return pd.DataFrame()
    if "close_time" in df.columns:
        ct = pd.to_datetime(df["close_time"], utc=True, errors="coerce")
        closed = df[ct <= pd.Timestamp(as_of_utc)].reset_index(drop=True)
        return closed
    return df.reset_index(drop=True)


@dataclass
class MarketSnapshot:
    signal_id: str
    symbol: str
    module: str
    direction: str
    timeframe: str
    candle_close_utc: datetime
    captured_at_utc: datetime
    close_price: float
    open_price: Optional[float] = None
    high_price: Optional[float] = None
    low_price: Optional[float] = None
    volume: Optional[float] = None
    ema20: Optional[float] = None
    ema50: Optional[float] = None
    ema200: Optional[float] = None
    rsi14: Optional[float] = None
    atr14: Optional[float] = None
    adx14: Optional[float] = None
    bb_upper: Optional[float] = None
    bb_middle: Optional[float] = None
    bb_lower: Optional[float] = None
    funding_rate: Optional[float] = None
    regime: Optional[str] = None
    regime_confirmation_count: int = 0
    btc_trend: Optional[str] = None
    open_positions_count: int = 0
    portfolio_risk_pct: float = 0.0
    account_equity: Optional[float] = None
    spread_pct: Optional[float] = None
    accepted: bool = False
    rejection_reason: Optional[str] = None
    missing_fields: List[str] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)
    snapshot_id: str = field(default_factory=lambda: f"SNAP-{uuid.uuid4().hex[:12]}")


class MarketSnapshotCollector:
    """Captures point-in-time market state on every accepted or rejected signal."""

    def __init__(self, repo: Optional[BrainRepository] = None):
        self.repo = repo

    def capture(
        self,
        signal_id: str,
        symbol: str,
        module: str,
        direction: str,
        entry_price: float,
        sl_price: float,
        tp1_price: Optional[float] = None,
        tp2_price: Optional[float] = None,
        quality_score: Optional[float] = None,
        accepted: bool = False,
        rejection_reason: Optional[str] = None,
        strategy_version: str = "V10",
        strategy_params: Optional[Dict[str, Any]] = None,
        execution_mode: str = "TESTNET",
        df_15m: Optional[pd.DataFrame] = None,
        df_1h: Optional[pd.DataFrame] = None,
        df_4h: Optional[pd.DataFrame] = None,
        btc_trend: Optional[str] = None,
        funding_rate: Optional[float] = None,
        regime: Optional[str] = None,
        regime_confirmation_count: int = 0,
        open_positions_count: int = 0,
        portfolio_risk_pct: float = 0.0,
        account_equity: Optional[float] = None,
        spread_pct: Optional[float] = None,
        as_of_utc: Optional[datetime] = None,
    ) -> MarketSnapshot:
        now_utc = as_of_utc or datetime.now(timezone.utc)
        missing: List[str] = []

        closed_15m = _filter_closed_candles(df_15m, now_utc)
        enriched_15m = _compute_snapshot_indicators(closed_15m)

        if enriched_15m.empty:
            missing.append("15m_ohlcv")
            candle_close_utc = now_utc
            last = {}
        else:
            last = enriched_15m.iloc[-1].to_dict()
            raw_ct = last.get("close_time") or last.get("open_time")
            if raw_ct is not None:
                candle_close_utc = pd.Timestamp(raw_ct).tz_convert("UTC").to_pydatetime()
            else:
                candle_close_utc = now_utc

        close_price = _safe_float(last.get("close")) or float(entry_price)
        ema20 = _safe_float(last.get("ema_20"))
        ema50 = _safe_float(last.get("ema_50"))
        ema200 = _safe_float(last.get("ema_200"))
        rsi14 = _safe_float(last.get("rsi_14"))
        atr14 = _safe_float(last.get("atr_14"))
        adx14 = _safe_float(last.get("adx_14"))
        bb_upper = _safe_float(last.get("bb_upper"))
        bb_middle = _safe_float(last.get("bb_middle"))
        bb_lower = _safe_float(last.get("bb_lower"))

        for field_name, val in [
            ("ema200", ema200),
            ("funding_rate", funding_rate),
            ("spread_pct", spread_pct),
            ("btc_trend", btc_trend),
            ("regime", regime),
        ]:
            if val is None:
                missing.append(field_name)

        # Higher timeframe summaries (1H & 4H closed candles only)
        htf_summary: Dict[str, Any] = {}
        for tf_name, tf_df in [("1h", df_1h), ("4h", df_4h)]:
            c_df = _compute_snapshot_indicators(_filter_closed_candles(tf_df, now_utc))
            if c_df.empty:
                missing.append(f"{tf_name}_ohlcv")
                htf_summary[tf_name] = None
            else:
                row = c_df.iloc[-1]
                htf_summary[tf_name] = {
                    "close": _safe_float(row.get("close")),
                    "ema20": _safe_float(row.get("ema_20")),
                    "ema50": _safe_float(row.get("ema_50")),
                    "rsi14": _safe_float(row.get("rsi_14")),
                    "adx14": _safe_float(row.get("adx_14")),
                }

        # Rolling series context for Step 06 FeatureEngine (purely past closed bars)
        series_ctx: Dict[str, Any] = {"htf": htf_summary, "regime_confirmation_count": regime_confirmation_count}
        if not enriched_15m.empty:
            series_ctx["ema20_prev3"] = _safe_float(enriched_15m["ema_20"].iloc[-4]) if len(enriched_15m) >= 4 else None
            series_ctx["ema50_prev3"] = _safe_float(enriched_15m["ema_50"].iloc[-4]) if len(enriched_15m) >= 4 else None
            series_ctx["adx_prev"] = _safe_float(enriched_15m["adx_14"].iloc[-2]) if len(enriched_15m) >= 2 else None
            series_ctx["rsi_prev"] = _safe_float(enriched_15m["rsi_14"].iloc[-2]) if len(enriched_15m) >= 2 else None
            series_ctx["atr_median_100"] = _safe_float(enriched_15m["atr_14"].tail(100).median())
            if len(enriched_15m) >= 21:
                series_ctx["vol_avg_20_prev"] = _safe_float(enriched_15m["volume"].iloc[-21:-1].mean())
            else:
                series_ctx["vol_avg_20_prev"] = None
            series_ctx["swing_high_20"] = _safe_float(enriched_15m["high"].tail(20).max())
            series_ctx["swing_low_20"] = _safe_float(enriched_15m["low"].tail(20).min())

        snap = MarketSnapshot(
            signal_id=signal_id,
            symbol=symbol,
            module=module,
            direction=direction,
            timeframe="15m",
            candle_close_utc=candle_close_utc,
            captured_at_utc=now_utc,
            close_price=close_price,
            open_price=_safe_float(last.get("open")),
            high_price=_safe_float(last.get("high")),
            low_price=_safe_float(last.get("low")),
            volume=_safe_float(last.get("volume")),
            ema20=ema20,
            ema50=ema50,
            ema200=ema200,
            rsi14=rsi14,
            atr14=atr14,
            adx14=adx14,
            bb_upper=bb_upper,
            bb_middle=bb_middle,
            bb_lower=bb_lower,
            funding_rate=_safe_float(funding_rate),
            regime=regime,
            regime_confirmation_count=regime_confirmation_count,
            btc_trend=btc_trend,
            open_positions_count=open_positions_count,
            portfolio_risk_pct=float(portfolio_risk_pct),
            account_equity=_safe_float(account_equity),
            spread_pct=_safe_float(spread_pct),
            accepted=accepted,
            rejection_reason=rejection_reason,
            missing_fields=missing,
            context=series_ctx,
        )

        if self.repo is not None:
            cfg_hash = hashlib.sha256(
                json.dumps(strategy_params or {}, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:16]
            self.repo.save_signal({
                "signal_id": signal_id,
                "symbol": symbol,
                "module": module,
                "engine": module,
                "direction": direction,
                "timeframe": "15m",
                "entry_price": float(entry_price),
                "sl_price": float(sl_price),
                "tp1_price": _safe_float(tp1_price),
                "tp2_price": _safe_float(tp2_price),
                "quality_score": _safe_float(quality_score),
                "accepted": accepted,
                "rejection_reason": rejection_reason,
                "strategy_version": strategy_version,
                "config_hash": cfg_hash,
                "execution_mode": execution_mode,
                "timestamp_utc": now_utc,
            })
            self.repo.save_market_snapshot({
                "snapshot_id": snap.snapshot_id,
                "signal_id": signal_id,
                "symbol": symbol,
                "timeframe": "15m",
                "candle_close_utc": candle_close_utc,
                "captured_at_utc": now_utc,
                "close_price": close_price,
                "ema20": ema20,
                "ema50": ema50,
                "ema200": ema200,
                "rsi14": rsi14,
                "atr14": atr14,
                "adx14": adx14,
                "bb_upper": bb_upper,
                "bb_middle": bb_middle,
                "bb_lower": bb_lower,
                "funding_rate": _safe_float(funding_rate),
                "regime": regime,
                "btc_trend": btc_trend,
                "open_positions_count": open_positions_count,
                "portfolio_risk_pct": float(portfolio_risk_pct),
                "account_equity": _safe_float(account_equity),
                "spread_pct": _safe_float(spread_pct),
                "missing_fields_json": missing,
                "raw_context_json": series_ctx,
            })

        return snap
