"""
T.R Technology — Pro Trader V10 Market Regime Detection
Evaluates shared market regime (STRONG_TREND, SIDEWAYS_RANGE, HIGH_VOLATILITY, LOW_LIQUIDITY_STALE)
using ADX(14), EMA20/EMA50 slope & alignment, ATR percentile, and BTC trend.
"""
from dataclasses import dataclass, asdict
from typing import Dict
import pandas as pd


@dataclass
class RegimeAssessment:
    regime: str                  # STRONG_TREND, SIDEWAYS_RANGE, HIGH_VOLATILITY, LOW_LIQUIDITY_STALE
    btc_trend: str               # BULLISH, BEARISH, NEUTRAL
    adx_14: float
    atr_pct: float
    atr_percentile: float        # 0-100 rank within recent lookback
    allow_engine1: bool
    allow_engine2: bool
    risk_multiplier: float       # 1.0 normal, 0.75 cautious, 0.5 high-vol, 0.0 paused
    reason: str

    def to_dict(self) -> Dict:
        return asdict(self)


class MarketRegimeDetector:
    """Shared regime classifier run before either engine submits trades."""

    def assess(self, btc_df_1h: pd.DataFrame) -> RegimeAssessment:
        if btc_df_1h is None or btc_df_1h.empty or len(btc_df_1h) < 30:
            return RegimeAssessment(
                regime="LOW_LIQUIDITY_STALE",
                btc_trend="NEUTRAL",
                adx_14=0.0,
                atr_pct=0.0,
                atr_percentile=50.0,
                allow_engine1=False,
                allow_engine2=False,
                risk_multiplier=0.0,
                reason="BTC 1H data missing or insufficient; halting new entries for safety.",
            )

        curr = btc_df_1h.iloc[-1]
        prev = btc_df_1h.iloc[-4]
        close = float(curr["close"])
        ema20 = float(curr["ema_20"])
        ema50 = float(curr["ema_50"])
        ema20_prev = float(prev["ema_20"])
        adx = float(curr["adx_14"])
        atr_pct = float(curr["atr_pct"])

        # ATR percentile over available lookback (up to 72 bars)
        atr_series = btc_df_1h["atr_pct"].dropna().tail(72)
        atr_percentile = float((atr_series < atr_pct).mean() * 100.0) if len(atr_series) >= 10 else 50.0

        # BTC Trend
        ema_slope_up = ema20 > ema20_prev
        ema_slope_down = ema20 < ema20_prev
        if close > ema20 and ema20 > ema50 and ema_slope_up:
            btc_trend = "BULLISH"
        elif close < ema20 and ema20 < ema50 and ema_slope_down:
            btc_trend = "BEARISH"
        else:
            btc_trend = "NEUTRAL"

        # Regime classification
        if atr_percentile >= 92.0 and atr_pct >= 1.8:
            return RegimeAssessment(
                regime="HIGH_VOLATILITY",
                btc_trend=btc_trend,
                adx_14=round(adx, 1),
                atr_pct=round(atr_pct, 2),
                atr_percentile=round(atr_percentile, 1),
                allow_engine1=True,
                allow_engine2=True,
                risk_multiplier=0.6,
                reason=f"High Volatility (ATR {atr_pct:.2f}%, {atr_percentile:.0f}th pct) — reducing position risk to 0.6x.",
            )

        if adx >= 24.0 and btc_trend in ("BULLISH", "BEARISH"):
            return RegimeAssessment(
                regime="STRONG_TREND",
                btc_trend=btc_trend,
                adx_14=round(adx, 1),
                atr_pct=round(atr_pct, 2),
                atr_percentile=round(atr_percentile, 1),
                allow_engine1=True,
                allow_engine2=True,
                risk_multiplier=1.0,
                reason=f"Strong {btc_trend} Trend (ADX {adx:.1f}) — aligned pullbacks and breakouts favored.",
            )

        return RegimeAssessment(
            regime="SIDEWAYS_RANGE",
            btc_trend=btc_trend,
            adx_14=round(adx, 1),
            atr_pct=round(atr_pct, 2),
            atr_percentile=round(atr_percentile, 1),
            allow_engine1=True,
            allow_engine2=True,
            risk_multiplier=0.85,
            reason=f"Sideways/Range Regime (ADX {adx:.1f}) — prioritizing 4H squeezes and high-score sweeps.",
        )
