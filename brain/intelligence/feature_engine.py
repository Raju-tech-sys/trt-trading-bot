"""Step 06 — Deterministic Numerical Feature Engineering Pipeline (24 v1.0 features)."""
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Dict, List, Optional

from brain.intelligence.market_snapshot import MarketSnapshot


FEATURE_VERSION = "v1.0.0"

FEATURE_NAMES: List[str] = [
    "ema20_distance_atr",
    "ema20_slope_atr",
    "ema50_slope_atr",
    "candle_body_ratio",
    "close_position",
    "upper_wick_ratio",
    "lower_wick_ratio",
    "atr_ratio",
    "volume_ratio",
    "adx_change",
    "rsi_change",
    "trend_alignment",
    "pullback_depth_atr",
    "candle_size_atr",
    "sl_distance_atr",
    "tp_distance_atr",
    "available_rr",
    "trading_cost_r",
    "btc_alignment",
    "bollinger_width",
    "funding_rate_norm",
    "trading_hour_utc",
    "day_of_week_utc",
    "portfolio_exposure_pct",
]


def _clean(val: Optional[float]) -> Optional[float]:
    if val is None:
        return None
    if math.isnan(val) or math.isinf(val):
        return None
    return round(float(val), 6)


def _safe_div(num: Optional[float], den: Optional[float]) -> Optional[float]:
    if num is None or den is None or den == 0:
        return None
    return _clean(num / den)


@dataclass
class FeatureVector:
    signal_id: str
    feature_version: str
    computed_at_utc: str
    features: Dict[str, Optional[float]]
    missing_indicators: Dict[str, int]


class FeatureEngine:
    """Computes deterministic, look-ahead-free numerical features from MarketSnapshot."""

    def __init__(self, feature_version: str = FEATURE_VERSION, estimated_roundtrip_cost_pct: float = 0.10):
        self.feature_version = feature_version
        self.estimated_roundtrip_cost_pct = estimated_roundtrip_cost_pct

    def compute(
        self,
        snapshot: MarketSnapshot,
        entry_price: float,
        sl_price: float,
        tp1_price: Optional[float] = None,
    ) -> FeatureVector:
        dir_sign = 1.0 if snapshot.direction.upper() == "LONG" else -1.0
        atr = snapshot.atr14 if (snapshot.atr14 and snapshot.atr14 > 0) else None
        close = snapshot.close_price
        open_p = snapshot.open_price
        high = snapshot.high_price
        low = snapshot.low_price
        ctx = snapshot.context or {}

        # 01-03: EMA distances & slopes (direction-normalized)
        ema20_dist = _safe_div((close - snapshot.ema20) * dir_sign, atr) if (snapshot.ema20 is not None and atr) else None
        ema20_p3 = ctx.get("ema20_prev3")
        ema50_p3 = ctx.get("ema50_prev3")
        ema20_slope = _safe_div((snapshot.ema20 - ema20_p3) * dir_sign, atr) if (snapshot.ema20 is not None and ema20_p3 is not None and atr) else None
        ema50_slope = _safe_div((snapshot.ema50 - ema50_p3) * dir_sign, atr) if (snapshot.ema50 is not None and ema50_p3 is not None and atr) else None

        # 04-07: Candle geometry
        rng = (high - low) if (high is not None and low is not None) else None
        if rng is not None and rng > 0 and open_p is not None:
            body_ratio = _safe_div(abs(close - open_p), rng)
            raw_close_pos = (close - low) / rng
            close_pos = _clean(raw_close_pos if dir_sign > 0 else (1.0 - raw_close_pos))
            upper_wick = _safe_div(high - max(open_p, close), rng)
            lower_wick = _safe_div(min(open_p, close) - low, rng)
        else:
            body_ratio = close_pos = upper_wick = lower_wick = None

        # 08-09: ATR & Volume ratios
        atr_ratio = _safe_div(atr, ctx.get("atr_median_100"))
        vol_ratio = _safe_div(snapshot.volume, ctx.get("vol_avg_20_prev"))

        # 10-11: ADX & RSI changes
        adx_prev = ctx.get("adx_prev")
        adx_change = _clean(snapshot.adx14 - adx_prev) if (snapshot.adx14 is not None and adx_prev is not None) else None
        rsi_prev = ctx.get("rsi_prev")
        rsi_change = _clean((snapshot.rsi14 - rsi_prev) * dir_sign) if (snapshot.rsi14 is not None and rsi_prev is not None) else None

        # 12: Higher-timeframe trend alignment (-1, 0, +1)
        htf = ctx.get("htf") or {}
        h1 = htf.get("1h")
        if h1 and h1.get("ema20") is not None and h1.get("ema50") is not None:
            h1_dir = 1.0 if h1["ema20"] > h1["ema50"] else (-1.0 if h1["ema20"] < h1["ema50"] else 0.0)
            trend_align = _clean(h1_dir * dir_sign)
        else:
            trend_align = None

        # 13: Pullback depth (ATR-normalized)
        sw_high = ctx.get("swing_high_20")
        sw_low = ctx.get("swing_low_20")
        if atr and sw_high is not None and sw_low is not None:
            pb = (sw_high - close) if dir_sign > 0 else (close - sw_low)
            pullback_depth = _safe_div(max(0.0, pb), atr)
        else:
            pullback_depth = None

        # 14: Candle size in ATR
        candle_size_atr = _safe_div(rng, atr)

        # 15-18: Risk/Reward & Trading Cost in R
        sl_dist = abs(entry_price - sl_price)
        sl_dist_atr = _safe_div(sl_dist, atr)
        tp_dist = abs(tp1_price - entry_price) if tp1_price is not None else None
        tp_dist_atr = _safe_div(tp_dist, atr)
        available_rr = _safe_div(tp_dist, sl_dist) if (tp_dist is not None and sl_dist > 0) else None
        sl_pct = (sl_dist / entry_price * 100.0) if entry_price > 0 else None
        trading_cost_r = _safe_div(self.estimated_roundtrip_cost_pct, sl_pct)

        # 19: BTC alignment
        if snapshot.btc_trend:
            b_up = snapshot.btc_trend.upper()
            btc_dir = 1.0 if b_up == "BULLISH" else (-1.0 if b_up == "BEARISH" else 0.0)
            btc_align = _clean(btc_dir * dir_sign)
        else:
            btc_align = None

        # 20: Bollinger Width
        if snapshot.bb_upper is not None and snapshot.bb_lower is not None and snapshot.bb_middle:
            bb_width = _safe_div(snapshot.bb_upper - snapshot.bb_lower, snapshot.bb_middle)
        else:
            bb_width = None

        # 21: Normalized funding rate (bps, direction-aware cost/tailwind)
        funding_norm = _clean(snapshot.funding_rate * 10000.0) if snapshot.funding_rate is not None else None

        # 22-24: Time & Portfolio exposure
        ts = snapshot.candle_close_utc
        hour_utc = float(ts.hour)
        dow_utc = float(ts.weekday())
        port_exp = _clean(snapshot.portfolio_risk_pct)

        features: Dict[str, Optional[float]] = {
            "ema20_distance_atr": ema20_dist,
            "ema20_slope_atr": ema20_slope,
            "ema50_slope_atr": ema50_slope,
            "candle_body_ratio": body_ratio,
            "close_position": close_pos,
            "upper_wick_ratio": upper_wick,
            "lower_wick_ratio": lower_wick,
            "atr_ratio": atr_ratio,
            "volume_ratio": vol_ratio,
            "adx_change": adx_change,
            "rsi_change": rsi_change,
            "trend_alignment": trend_align,
            "pullback_depth_atr": pullback_depth,
            "candle_size_atr": candle_size_atr,
            "sl_distance_atr": sl_dist_atr,
            "tp_distance_atr": tp_dist_atr,
            "available_rr": available_rr,
            "trading_cost_r": trading_cost_r,
            "btc_alignment": btc_align,
            "bollinger_width": bb_width,
            "funding_rate_norm": funding_norm,
            "trading_hour_utc": hour_utc,
            "day_of_week_utc": dow_utc,
            "portfolio_exposure_pct": port_exp,
        }

        missing_indicators = {f"missing_{k}": (1 if v is None else 0) for k, v in features.items()}

        return FeatureVector(
            signal_id=snapshot.signal_id,
            feature_version=self.feature_version,
            computed_at_utc=datetime.now(timezone.utc).isoformat(),
            features=features,
            missing_indicators=missing_indicators,
        )
