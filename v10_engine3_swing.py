"""
T.R Technology — Pro Trader V10 Engine 3: Swing Trend Follower
Implements the Multi-Timeframe Swing Trading Strategy (Weekly + Daily + 4H + 1H):
- Trend alignment: Weekly (1W) + Daily (1D) EMA20/EMA50 + ADX >= 20
- Pullback zone: 4H EMA20/50 or Fibonacci retracement (0.382 - 0.618)
- Entry trigger: 1H Pullback EMA20/EMA50 reclaim or 4H Breakout Retest + MACD + Volume surge
- 3-Tier Exits: TP1 = 1.5R (50%), TP2 = 3.0R (30%), TP3 Runner = 5.0R (20%)
"""
import time
from dataclasses import dataclass, field, asdict
from typing import Dict, Optional, Tuple
import pandas as pd

from v10_data import BinanceV10Client
from v10_engines import CandidateSignal, _grade_from_score


DEFAULT_SWING_CONFIG = {
    "ema_fast": 20,
    "ema_slow": 50,
    "rsi_period": 14,
    "atr_period": 14,
    "lookback_swings": 50,
    "fib_levels": [0.236, 0.382, 0.5, 0.618, 0.786],
    "min_rr": 2.0,
    "min_score": 70,
    "max_sl_pct": 3.0,
    "min_vol_ratio": 1.2,
}


@dataclass
class SwingSignal:
    symbol: str
    direction: str                  # LONG or SHORT
    trigger_type: str               # PULLBACK_EMA20, PULLBACK_EMA50, BREAKOUT_RETEST
    entry_price: float
    sl_price: float
    tp1_price: float                # 1.5R (50%)
    tp2_price: float                # 3.0R (30%)
    tp3_price: float                # 5.0R (20% Runner)
    sl_dist_pct: float
    rr_ratio: float
    quality_score: int
    quality_grade: str
    fib_zone: str
    tf_trends: Dict[str, str]
    score_components: Dict[str, int] = field(default_factory=dict)
    vol_ratio_1h: float = 1.0
    reason: str = ""
    timestamp: float = 0.0

    def to_dict(self) -> Dict:
        return asdict(self)


class SwingTrendEngine:
    """Engine 3 — Multi-Timeframe Swing Trend Follower (1W + 1D + 4H + 1H)."""

    def __init__(self, client: BinanceV10Client, config: Optional[Dict] = None):
        self.client = client
        self.config = {**DEFAULT_SWING_CONFIG, **(config or {})}

    def fetch_multi_tf(self, symbol: str) -> Dict[str, pd.DataFrame]:
        return {
            "1w": self.client.fetch_klines(symbol, "1w", limit=60, cache_ttl=600.0),
            "1d": self.client.fetch_klines(symbol, "1d", limit=70, cache_ttl=300.0),
            "4h": self.client.fetch_klines(symbol, "4h", limit=70, cache_ttl=120.0),
            "1h": self.client.fetch_klines(symbol, "1h", limit=60, cache_ttl=45.0),
        }

    @staticmethod
    def analyze_timeframe(df: pd.DataFrame) -> Dict:
        if df is None or df.empty or len(df) < 20:
            return {"trend": "NEUTRAL", "adx": 0.0, "rsi": 50.0, "atr": 0.0, "vol_ratio": 1.0}

        curr = df.iloc[-1]
        close = float(curr["close"])
        ema20 = float(curr["ema_20"])
        ema50 = float(curr["ema_50"])
        adx = float(curr["adx_14"])
        rsi = float(curr["rsi_14"])
        atr = float(curr["atr_14"])
        avg_vol = float(df.iloc[-21:-1]["volume"].mean()) if len(df) >= 21 else float(df["volume"].mean())
        vol_ratio = float(curr["volume"] / avg_vol) if avg_vol > 0 else 1.0

        # Basic HH/HL or LH/LL check
        half = max(5, len(df) // 2)
        recent_hi = float(df.iloc[-half:]["high"].max())
        prior_hi = float(df.iloc[:-half]["high"].max())
        recent_lo = float(df.iloc[-half:]["low"].min())
        prior_lo = float(df.iloc[:-half]["low"].min())

        if ema20 > ema50 and close > ema20 and recent_lo >= prior_lo * 0.99:
            trend = "BULLISH"
        elif ema20 < ema50 and close < ema20 and recent_hi <= prior_hi * 1.01:
            trend = "BEARISH"
        elif ema20 > ema50 and close > ema50:
            trend = "BULLISH"
        elif ema20 < ema50 and close < ema50:
            trend = "BEARISH"
        else:
            trend = "NEUTRAL"

        return {
            "trend": trend,
            "close": close,
            "ema20": ema20,
            "ema50": ema50,
            "adx": adx,
            "rsi": rsi,
            "atr": atr,
            "vol_ratio": vol_ratio,
        }

    @staticmethod
    def _compute_fib_zone(df_4h: pd.DataFrame, direction: str, close: float) -> Tuple[bool, str]:
        """Check if 4H price is near EMA20/50 or 0.382-0.618 Fibonacci retracement."""
        if df_4h is None or len(df_4h) < 30:
            return False, "NONE"
        win = df_4h.tail(50)
        sw_high = float(win["high"].max())
        sw_low = float(win["low"].min())
        rng = sw_high - sw_low
        if rng <= 0:
            return False, "NONE"

        if direction == "LONG":
            retrace = (sw_high - close) / rng
        else:
            retrace = (close - sw_low) / rng

        if 0.236 <= retrace <= 0.382:
            return True, "FIB_0.382"
        if 0.382 < retrace <= 0.55:
            return True, "FIB_0.500"
        if 0.55 < retrace <= 0.65:
            return True, "FIB_0.618"

        c4 = df_4h.iloc[-1]
        ema20_4h = float(c4["ema_20"])
        ema50_4h = float(c4["ema_50"])
        if min(abs(close - ema20_4h), abs(close - ema50_4h)) / close <= 0.015:
            return True, "EMA_PULLBACK"
        return False, "NONE"

    def check_entry_trigger(self, df_1h: pd.DataFrame, df_4h: pd.DataFrame, direction: str) -> Optional[str]:
        """Detect 1H Pullback EMA20, Pullback EMA50, or 4H Breakout Retest."""
        if df_1h is None or len(df_1h) < 25 or df_4h is None or len(df_4h) < 25:
            return None

        c1 = df_1h.iloc[-1]
        p1 = df_1h.iloc[-2]
        close = float(c1["close"])
        prev_close = float(p1["close"])
        ema20 = float(c1["ema_20"])
        ema50 = float(c1["ema_50"])
        hist_now = float(c1.get("macd_hist", 0.0))
        hist_prev = float(p1.get("macd_hist", 0.0))

        avg_vol = float(df_1h.iloc[-21:-1]["volume"].mean())
        vol_ratio = float(c1["volume"] / avg_vol) if avg_vol > 0 else 1.0
        if vol_ratio < float(self.config["min_vol_ratio"]):
            return None

        if direction == "LONG":
            macd_turn = hist_now > hist_prev
            # 1. Pullback EMA20 reclaim
            if prev_close <= float(p1["ema_20"]) * 1.002 and close > ema20 and macd_turn:
                return "PULLBACK_EMA20"
            # 2. Pullback EMA50 reclaim
            if prev_close <= float(p1["ema_50"]) * 1.002 and close > ema50:
                return "PULLBACK_EMA50"
            # 3. 4H Breakout Retest
            prior_4h_high = float(df_4h.iloc[-21:-1]["high"].max())
            if float(df_4h.iloc[-1]["close"]) > prior_4h_high and float(c1["low"]) <= prior_4h_high * 1.006 and close > prior_4h_high:
                return "BREAKOUT_RETEST"
        else:
            macd_turn = hist_now < hist_prev
            if prev_close >= float(p1["ema_20"]) * 0.998 and close < ema20 and macd_turn:
                return "PULLBACK_EMA20"
            if prev_close >= float(p1["ema_50"]) * 0.998 and close < ema50:
                return "PULLBACK_EMA50"
            prior_4h_low = float(df_4h.iloc[-21:-1]["low"].min())
            if float(df_4h.iloc[-1]["close"]) < prior_4h_low and float(c1["high"]) >= prior_4h_low * 0.994 and close < prior_4h_low:
                return "BREAKOUT_RETEST"

        return None

    def calculate_levels(
        self,
        direction: str,
        entry: float,
        df_1d: pd.DataFrame,
        df_4h: pd.DataFrame,
        price_prec: int,
    ) -> Optional[Tuple[float, float, float, float, float, float]]:
        """Compute structural SL (capped at max_sl_pct) and 3-tier TP1(1.5R), TP2(3.0R), TP3(5.0R)."""
        atr_4h = float(df_4h.iloc[-1]["atr_14"])
        sw_4h_low = float(df_4h.tail(16)["low"].min())
        sw_4h_high = float(df_4h.tail(16)["high"].max())
        sw_1d_low = float(df_1d.tail(7)["low"].min())
        sw_1d_high = float(df_1d.tail(7)["high"].max())

        max_sl = float(self.config["max_sl_pct"]) / 100.0
        if direction == "LONG":
            raw_sl = min(sw_4h_low, max(sw_1d_low, entry - 1.5 * atr_4h))
            if raw_sl >= entry * 0.993:
                raw_sl = entry - 1.5 * atr_4h
            if ((entry - raw_sl) / entry) > max_sl:
                raw_sl = entry * (1.0 - max_sl)
            sl_dist = entry - raw_sl
            if sl_dist <= 0:
                return None
            tp1 = round(entry + 1.5 * sl_dist, price_prec)
            tp2 = round(entry + 3.0 * sl_dist, price_prec)
            tp3 = round(entry + 5.0 * sl_dist, price_prec)
        else:
            raw_sl = max(sw_4h_high, min(sw_1d_high, entry + 1.5 * atr_4h))
            if raw_sl <= entry * 1.007:
                raw_sl = entry + 1.5 * atr_4h
            if ((raw_sl - entry) / entry) > max_sl:
                raw_sl = entry * (1.0 + max_sl)
            sl_dist = raw_sl - entry
            if sl_dist <= 0:
                return None
            tp1 = round(entry - 1.5 * sl_dist, price_prec)
            tp2 = round(entry - 3.0 * sl_dist, price_prec)
            tp3 = round(entry - 5.0 * sl_dist, price_prec)

        sl_price = round(raw_sl, price_prec)
        sl_dist_pct = round((sl_dist / entry) * 100.0, 2)
        if sl_dist_pct < 0.60 or sl_dist_pct > float(self.config["max_sl_pct"]) + 0.05:
            return None

        rr = round(abs(tp2 - entry) / sl_dist, 2)
        if rr < float(self.config["min_rr"]):
            return None

        return sl_price, tp1, tp2, tp3, sl_dist_pct, rr

    def evaluate(self, symbol: str, regime_bias: str = "NEUTRAL") -> Optional[SwingSignal]:
        if self.client.testnet and symbol not in self.client.testnet_symbols:
            return None

        tfs = self.fetch_multi_tf(symbol)
        df_1w, df_1d, df_4h, df_1h = tfs["1w"], tfs["1d"], tfs["4h"], tfs["1h"]
        if df_1d.empty or df_4h.empty or df_1h.empty or len(df_1d) < 30 or len(df_4h) < 30 or len(df_1h) < 25:
            return None

        a_1d = self.analyze_timeframe(df_1d)
        a_4h = self.analyze_timeframe(df_4h)
        a_1h = self.analyze_timeframe(df_1h)
        has_1w = not df_1w.empty and len(df_1w) >= 20
        a_1w = self.analyze_timeframe(df_1w) if has_1w else {"trend": a_1d["trend"]}

        # Require Weekly + Daily alignment and ADX >= 20 on Daily or 4H
        if a_1d["trend"] == "NEUTRAL":
            return None
        if has_1w and a_1w["trend"] != "NEUTRAL" and a_1w["trend"] != a_1d["trend"]:
            return None
        if max(a_1d["adx"], a_4h["adx"]) < 20.0:
            return None

        direction = "LONG" if a_1d["trend"] == "BULLISH" else "SHORT"

        # Daily RSI momentum check
        if direction == "LONG" and a_1d["rsi"] <= 50.0:
            return None
        if direction == "SHORT" and a_1d["rsi"] >= 50.0:
            return None

        entry = float(df_1h.iloc[-1]["close"])
        in_zone, fib_zone = self._compute_fib_zone(df_4h, direction, entry)
        if not in_zone:
            return None

        trigger = self.check_entry_trigger(df_1h, df_4h, direction)
        if not trigger:
            return None

        _, price_prec = self.client.get_symbol_precision(symbol)
        levels = self.calculate_levels(direction, entry, df_1d, df_4h, price_prec)
        if not levels:
            return None
        sl_price, tp1, tp2, tp3, sl_dist_pct, rr = levels

        # V10-compatible 0-100 Scorecard (from swing_trade_analysis.md)
        pts_trend = 25 if (has_1w and a_1w["trend"] == a_1d["trend"]) else 18
        pts_pb = 20 if fib_zone in ("FIB_0.382", "FIB_0.500", "FIB_0.618") else 15
        pts_vol = 15 if a_1h["vol_ratio"] >= 1.5 else (11 if a_1h["vol_ratio"] >= 1.2 else 6)
        pts_rsi = 10 if ((direction == "LONG" and 50 < a_1d["rsi"] < 72) or (direction == "SHORT" and 28 < a_1d["rsi"] < 50)) else 5
        hist_1h = float(df_1h.iloc[-1].get("macd_hist", 0.0))
        pts_macd = 10 if ((direction == "LONG" and hist_1h > 0) or (direction == "SHORT" and hist_1h < 0)) else 6
        pts_fib = 10 if fib_zone.startswith("FIB_") else 5
        pts_rr = 10 if rr >= 2.5 else 7

        score_components = {
            "trend_alignment": pts_trend,
            "pullback_quality": pts_pb,
            "volume": pts_vol,
            "rsi_momentum": pts_rsi,
            "macd": pts_macd,
            "fib_confluence": pts_fib,
            "risk_reward": pts_rr,
        }
        quality_score = min(100, sum(score_components.values()))
        if quality_score < int(self.config["min_score"]):
            return None

        grade = _grade_from_score(quality_score)
        return SwingSignal(
            symbol=symbol,
            direction=direction,
            trigger_type=trigger,
            entry_price=round(entry, price_prec),
            sl_price=sl_price,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            sl_dist_pct=sl_dist_pct,
            rr_ratio=rr,
            quality_score=quality_score,
            quality_grade=grade,
            fib_zone=fib_zone,
            tf_trends={"1w": a_1w["trend"], "1d": a_1d["trend"], "4h": a_4h["trend"], "1h": a_1h["trend"]},
            score_components=score_components,
            vol_ratio_1h=round(a_1h["vol_ratio"], 2),
            reason=f"Multi-TF Swing ({a_1w['trend']}/{a_1d['trend']}) | {trigger} | {fib_zone} | Vol {a_1h['vol_ratio']:.2f}x | R:R 1:{rr}",
            timestamp=float(df_1h.iloc[-1]["open_time"].timestamp()),
        )

    def to_candidate_signal(self, sig: SwingSignal) -> CandidateSignal:
        target_move = round(abs(sig.tp2_price - sig.entry_price) / sig.entry_price * 100.0, 2) if sig.entry_price > 0 else 0.0
        sig_id = f"{sig.symbol}_{sig.direction}_ENGINE_3_SWING_{int(sig.timestamp)}"
        return CandidateSignal(
            signal_id=sig_id,
            symbol=sig.symbol,
            direction=sig.direction,
            engine="ENGINE_3_SWING",
            module=f"SWING_TREND_{sig.trigger_type}",
            entry_price=sig.entry_price,
            current_price=sig.entry_price,
            sl_price=sig.sl_price,
            tp1_price=sig.tp1_price,
            tp2_price=sig.tp2_price,
            target_move_pct=target_move,
            sl_dist_pct=sig.sl_dist_pct,
            rr_ratio=sig.rr_ratio,
            quality_score=sig.quality_score,
            quality_grade=sig.quality_grade,
            score_components=sig.score_components,
            trigger_type=sig.trigger_type,
            vol_surge=sig.vol_ratio_1h,
            box_pct=0.0,
            disp_pct=0.0,
            htf_bias=sig.tf_trends.get("1d", "NEUTRAL"),
            reason=sig.reason,
            detected_timestamp=time.time(),
            spread_ok=True,
            atr_valid=True,
        )
