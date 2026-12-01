"""
T.R Technology — Pro Trader V10 Trading Engines
- Engine 1: SMC Pullback Reversal (1H + 15M + 5M, 10-coin core watchlist)
- Engine 2: Institutional Universe Breakout (4H Squeeze + 1H Trend + Stateful Retest)
Both emit standardized CandidateSignal objects with transparent 0-100 scorecards.
"""
import time
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
import pandas as pd

from v10_data import BinanceV10Client
from v10_regime import RegimeAssessment


CORE_WATCHLIST = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "DOGEUSDT",
    "XRPUSDT", "SUIUSDT", "NEARUSDT", "AVAXUSDT", "LINKUSDT",
]


@dataclass
class CandidateSignal:
    signal_id: str
    symbol: str
    direction: str                  # LONG or SHORT
    engine: str                     # ENGINE_1_SMC or ENGINE_2_BREAKOUT
    module: str
    entry_price: float
    current_price: float
    sl_price: float
    tp1_price: float                # 1.8R (50%)
    tp2_price: float                # 3.5R (30%) + 20% Runner
    target_move_pct: float
    sl_dist_pct: float
    rr_ratio: float
    quality_score: int              # 0-100
    quality_grade: str              # A+ Institutional (85-100), A High Probability (75-84), Watch Only (<75)
    score_components: Dict[str, int] = field(default_factory=dict)
    trigger_type: str = "MARKET_TRIGGER"
    vol_surge: float = 1.0
    box_pct: float = 0.0
    disp_pct: float = 0.0
    htf_bias: str = "NEUTRAL"
    reason: str = ""
    detected_timestamp: float = 0.0
    spread_ok: bool = True
    atr_valid: bool = True

    def to_dict(self) -> Dict:
        return asdict(self)


def _grade_from_score(score: int) -> str:
    if score >= 85:
        return "A+ Institutional"
    if score >= 75:
        return "A High Probability"
    return "Watch Only (<75)"


def _detect_fvg(df: pd.DataFrame, direction: str, lookback: int = 12) -> bool:
    """Detect an unmitigated 3-candle Fair Value Gap (FVG) in the trade direction."""
    if df is None or len(df) < lookback + 3:
        return False
    sub = df.tail(lookback).reset_index(drop=True)
    last_close = float(sub.iloc[-1]["close"])
    for i in range(2, len(sub) - 1):
        c0_high = float(sub.iloc[i - 2]["high"])
        c0_low = float(sub.iloc[i - 2]["low"])
        c2_high = float(sub.iloc[i]["high"])
        c2_low = float(sub.iloc[i]["low"])
        if direction == "LONG" and c2_low > c0_high:
            # Unmitigated if price hasn't closed completely below c0_high
            if last_close >= c0_high:
                return True
        elif direction == "SHORT" and c2_high < c0_low:
            if last_close <= c0_low:
                return True
    return False


def _detect_sweep_and_structure(df_15m: pd.DataFrame, direction: str) -> Tuple[bool, bool, float, float]:
    """
    Detect 15M liquidity sweep and BOS/CHoCH structure shift.
    Returns: (has_sweep, has_bos_choch, swing_low, swing_high)
    """
    if df_15m is None or len(df_15m) < 24:
        return False, False, 0.0, 0.0

    prior = df_15m.iloc[-22:-6]
    recent = df_15m.iloc[-6:]
    prior_low = float(prior["low"].min())
    prior_high = float(prior["high"].max())
    recent_low = float(recent["low"].min())
    recent_high = float(recent["high"].max())
    curr_close = float(recent.iloc[-1]["close"])

    if direction == "LONG":
        # Sell-side liquidity sweep: wicked below prior_low, closed back above it
        swept = recent_low < prior_low and curr_close > prior_low
        # BOS / CHoCH: closed above recent 6-bar internal high or prior mid-high
        internal_high = float(df_15m.iloc[-10:-2]["high"].max())
        bos = curr_close > internal_high or curr_close > float(recent.iloc[:-1]["high"].max())
        return swept, bos, min(prior_low, recent_low), max(prior_high, recent_high)
    else:
        swept = recent_high > prior_high and curr_close < prior_high
        internal_low = float(df_15m.iloc[-10:-2]["low"].min())
        bos = curr_close < internal_low or curr_close < float(recent.iloc[:-1]["low"].min())
        return swept, bos, min(prior_low, recent_low), max(prior_high, recent_high)


class SMCPullbackEngine:
    """Engine 1 — SMC Pullback Reversal (1H + 15M + 5M) on 10-coin Core Watchlist."""

    def __init__(self, client: BinanceV10Client):
        self.client = client
        self.watchlist = list(CORE_WATCHLIST)

    def evaluate(self, symbol: str, regime: RegimeAssessment) -> Optional[CandidateSignal]:
        if symbol not in self.client.testnet_symbols and self.client.testnet:
            return None

        df_1h = self.client.fetch_klines(symbol, "1h", limit=70, cache_ttl=30.0)
        df_15m = self.client.fetch_klines(symbol, "15m", limit=60, cache_ttl=20.0)
        df_5m = self.client.fetch_klines(symbol, "5m", limit=40, cache_ttl=15.0)
        if df_1h.empty or df_15m.empty or df_5m.empty or len(df_1h) < 30 or len(df_15m) < 24 or len(df_5m) < 20:
            return None

        c1h = df_1h.iloc[-1]
        c15 = df_15m.iloc[-1]
        c5 = df_5m.iloc[-1]

        # 1H Trend & Structure
        close_1h = float(c1h["close"])
        ema20_1h = float(c1h["ema_20"])
        ema50_1h = float(c1h["ema_50"])
        if close_1h > ema20_1h and ema20_1h > ema50_1h:
            bias = "BULLISH"
        elif close_1h < ema20_1h and ema20_1h < ema50_1h:
            bias = "BEARISH"
        else:
            return None

        # Strong trend regime: reject countertrend vs BTC
        if regime.regime == "STRONG_TREND" and regime.btc_trend in ("BULLISH", "BEARISH"):
            if (bias == "BULLISH" and regime.btc_trend == "BEARISH") or (bias == "BEARISH" and regime.btc_trend == "BULLISH"):
                return None

        direction = "LONG" if bias == "BULLISH" else "SHORT"

        # 5M Trigger (Completed candle)
        close_5 = float(c5["close"])
        open_5 = float(c5["open"])
        high_5 = float(c5["high"])
        low_5 = float(c5["low"])
        rng_5 = high_5 - low_5
        if rng_5 <= 0:
            return None
        displacement = abs(close_5 - open_5) / rng_5
        avg_vol_5 = float(df_5m.iloc[-15:-1]["volume"].mean())
        vol_surge = float(c5["volume"] / avg_vol_5) if avg_vol_5 > 0 else 1.0

        if displacement < 0.40 or vol_surge < 1.15:
            return None

        ema20_5 = float(c5["ema_20"])
        if direction == "LONG" and not (close_5 > open_5 and close_5 > ema20_5):
            return None
        if direction == "SHORT" and not (close_5 < open_5 and close_5 < ema20_5):
            return None

        # 15M Structure, Liquidity Sweep, FVG, RSI, ATR
        has_sweep, has_bos, swing_low, swing_high = _detect_sweep_and_structure(df_15m, direction)
        has_fvg = _detect_fvg(df_15m, direction, lookback=12) or _detect_fvg(df_5m, direction, lookback=10)
        rsi_15 = float(c15["rsi_14"])
        atr_15 = float(c15["atr_14"])

        # Sideways regime requires clear sweep or structure shift
        if regime.regime == "SIDEWAYS_RANGE" and not (has_sweep or has_bos):
            return None

        # RSI Context Check (Blueprint: Bullish 45-68, Bearish 32-55)
        rsi_ok = (45.0 <= rsi_15 <= 68.0) if direction == "LONG" else (32.0 <= rsi_15 <= 55.0)
        if (direction == "LONG" and rsi_15 > 72.0) or (direction == "SHORT" and rsi_15 < 28.0):
            return None

        # Structural Stop with 0.25 * ATR(14) buffer
        qty_prec, price_prec = self.client.get_symbol_precision(symbol)
        atr_buf = 0.25 * atr_15
        if direction == "LONG":
            raw_sl = min(swing_low, float(df_15m.iloc[-6:]["low"].min())) - atr_buf
            sl_dist = close_5 - raw_sl
        else:
            raw_sl = max(swing_high, float(df_15m.iloc[-6:]["high"].max())) + atr_buf
            sl_dist = raw_sl - close_5

        sl_dist_pct = (sl_dist / close_5) * 100.0 if close_5 > 0 else 0.0
        if sl_dist_pct < 0.70:
            sl_dist_pct = 0.90
            raw_sl = close_5 * (0.991 if direction == "LONG" else 1.009)
            sl_dist = abs(close_5 - raw_sl)
        atr_valid = 0.60 <= sl_dist_pct <= 2.40
        if not atr_valid:
            return None

        # Spread / Liquidity Check
        book = self.client.fetch_book_quality(symbol)
        if not book["spread_ok"]:
            return None

        # Engine 1 Scorecard (0-100)
        pts_1h = 15
        pts_bos = 15 if has_bos else 6
        pts_sweep = 20 if has_sweep else 5
        pts_fvg = 10 if has_fvg else 3
        pts_ema5 = 10
        pts_disp = 10 if displacement >= 0.55 else 6
        pts_vol = 10 if vol_surge >= 1.6 else (7 if vol_surge >= 1.3 else 5)
        pts_rsi = 5 if rsi_ok else 2
        pts_atr = 5 if atr_valid else 0

        score_components = {
            "1H_trend": pts_1h,
            "15M_BOS_CHoCH": pts_bos,
            "liquidity_sweep": pts_sweep,
            "FVG_quality": pts_fvg,
            "5M_EMA20": pts_ema5,
            "displacement": pts_disp,
            "volume_surge": pts_vol,
            "RSI_context": pts_rsi,
            "ATR_validity": pts_atr,
        }
        quality_score = min(100, sum(score_components.values()))
        grade = _grade_from_score(quality_score)

        sl_price = round(raw_sl, price_prec)
        if direction == "LONG":
            tp1_price = round(close_5 + 1.8 * sl_dist, price_prec)
            tp2_price = round(close_5 + 3.5 * sl_dist, price_prec)
        else:
            tp1_price = round(close_5 - 1.8 * sl_dist, price_prec)
            tp2_price = round(close_5 - 3.5 * sl_dist, price_prec)
        target_move = round(abs(tp2_price - close_5) / close_5 * 100.0, 2)

        now_ts = time.time()
        bar_ts = int(c5["open_time"].timestamp())
        sig_id = f"{symbol}_{direction}_ENGINE_1_SMC_{bar_ts}"

        return CandidateSignal(
            signal_id=sig_id,
            symbol=symbol,
            direction=direction,
            engine="ENGINE_1_SMC",
            module="ENGINE 1 (SMC PULLBACK REVERSAL)",
            entry_price=round(close_5, price_prec),
            current_price=round(close_5, price_prec),
            sl_price=sl_price,
            tp1_price=tp1_price,
            tp2_price=tp2_price,
            target_move_pct=target_move,
            sl_dist_pct=round(sl_dist_pct, 2),
            rr_ratio=3.5,
            quality_score=quality_score,
            quality_grade=grade,
            score_components=score_components,
            trigger_type="MARKET_TRIGGER",
            vol_surge=round(vol_surge, 2),
            box_pct=2.0,
            disp_pct=round(displacement * 100.0, 1),
            htf_bias=bias,
            reason=(
                f"SMC {direction}: 1H {bias} | Sweep={'Yes' if has_sweep else 'No'} | "
                f"BOS={'Yes' if has_bos else 'No'} | FVG={'Yes' if has_fvg else 'No'} | "
                f"RSI {rsi_15:.1f} | Vol {vol_surge:.2f}x"
            ),
            detected_timestamp=now_ts,
            spread_ok=book["spread_ok"],
            atr_valid=atr_valid,
        )


class InstitutionalBreakoutEngine:
    """Engine 2 — Institutional Universe Breakout (4H Squeeze + 1H Trend + Stateful Retest)."""

    def __init__(self, client: BinanceV10Client, min_volume_usd: float = 10_000_000):
        self.client = client
        self.min_volume_usd = min_volume_usd
        # Stateful retest tracker: symbol -> {direction, box_high, box_low, box_pct, breakout_bar_ts, bars_waited, vol_surge, disp_pct}
        self.retest_watch: Dict[str, Dict] = {}

    def scan_universe(self, regime: RegimeAssessment, max_candidates: int = 35) -> Dict:
        tickers = self.client.fetch_24h_tickers()
        liquid = []
        for t in tickers:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT"):
                continue
            qvol = float(t.get("quoteVolume", 0))
            if qvol < self.min_volume_usd:
                continue
            liquid.append({
                "symbol": sym,
                "change": round(float(t.get("priceChangePercent", 0)), 2),
                "volume_usd": qvol,
                "price": float(t.get("lastPrice", 0)),
                "high": float(t.get("highPrice", 0)),
                "low": float(t.get("lowPrice", 0)),
            })

        gainers = sorted(liquid, key=lambda x: x["change"], reverse=True)[:10]
        losers = sorted(liquid, key=lambda x: x["change"])[:10]
        liquid_by_vol = sorted(liquid, key=lambda x: x["volume_usd"], reverse=True)

        # Equal-merit candidate pool: Top Gainers + Top Losers + Top Liquid by Volume (no hardcoded coin favoritism)
        pool: List[str] = []
        for g in gainers[:6]:
            if g["symbol"] not in pool:
                pool.append(g["symbol"])
        for l in losers[:6]:
            if l["symbol"] not in pool:
                pool.append(l["symbol"])
        for item in liquid_by_vol[:30]:
            if item["symbol"] not in pool:
                pool.append(item["symbol"])
        pool = pool[:max_candidates]

        candidates: List[CandidateSignal] = []
        squeezes: List[Dict] = []

        for sym in pool:
            if self.client.testnet and sym not in self.client.testnet_symbols:
                continue
            sig, sq = self._analyze_symbol(sym, regime)
            if sig:
                candidates.append(sig)
            if sq:
                squeezes.append(sq)
            time.sleep(0.03)

        squeezes.sort(key=lambda x: x["box_pct"])
        candidates.sort(key=lambda x: x.quality_score, reverse=True)

        overview = {
            "total_eligible": len(liquid),
            "gainers": gainers[:8],
            "losers": losers[:8],
        }
        return {
            "overview": overview,
            "candidates": candidates,
            "squeezes": squeezes[:10],
            "scanned_count": len(pool),
            "pool_symbols": pool,
        }

    def _analyze_symbol(self, symbol: str, regime: RegimeAssessment) -> Tuple[Optional[CandidateSignal], Optional[Dict]]:
        df_15m = self.client.fetch_klines(symbol, "15m", limit=40, cache_ttl=30.0)
        df_1h = self.client.fetch_klines(symbol, "1h", limit=35, cache_ttl=30.0)
        if df_15m.empty or df_1h.empty or len(df_15m) < 22 or len(df_1h) < 22:
            return None, None

        # 4H Squeeze Box: 16 completed 15m candles (4 hours of consolidation) before latest completed 15m candle
        box_df = df_15m.iloc[-17:-1]
        curr_4h = df_15m.iloc[-1]
        box_high = float(box_df["high"].max())
        box_low = float(box_df["low"].min())
        mid_box = (box_high + box_low) / 2.0
        box_pct = ((box_high - box_low) / mid_box * 100.0) if mid_box > 0 else 99.0

        close = float(curr_4h["close"])
        open_p = float(curr_4h["open"])
        high = float(curr_4h["high"])
        low = float(curr_4h["low"])
        rng = high - low
        disp = (abs(close - open_p) / rng) if rng > 0 else 0.0
        avg_vol = float(df_15m.iloc[-17:-1]["volume"].mean())
        vol_surge = float(curr_4h["volume"] / avg_vol) if avg_vol > 0 else 1.0

        upper_wick = (high - max(close, open_p)) / rng if rng > 0 else 1.0
        lower_wick = (min(close, open_p) - low) / rng if rng > 0 else 1.0

        # 1H EMA20 trend
        c1h = df_1h.iloc[-1]
        close_1h = float(c1h["close"])
        ema20_1h = float(c1h["ema_20"])
        htf_bias = "BULLISH" if close_1h > ema20_1h else ("BEARISH" if close_1h < ema20_1h else "NEUTRAL")
        atr_1h = float(c1h["atr_14"])

        # BBWidth compression check
        bbw_now = float(curr_4h["bb_width_pct"])
        bbw_med = float(df_15m["bb_width_pct"].tail(20).median())
        compressed = (box_pct <= 3.8) and (bbw_now <= max(bbw_med * 1.15, 4.5))

        is_bullish_brk = (
            close > box_high and close > open_p and box_pct <= 3.8
            and disp >= 0.55 and vol_surge >= 1.35 and upper_wick < 0.28 and htf_bias != "BEARISH"
        )
        is_bearish_brk = (
            close < box_low and close < open_p and box_pct <= 3.8
            and disp >= 0.55 and vol_surge >= 1.35 and lower_wick < 0.28 and htf_bias != "BULLISH"
        )

        # Stateful Retest Tracking (up to 6 completed 1H candles)
        bar_1h_ts = int(c1h["open_time"].timestamp())
        retest_confirmed = False
        if is_bullish_brk or is_bearish_brk:
            b_dir = "LONG" if is_bullish_brk else "SHORT"
            self.retest_watch[symbol] = {
                "direction": b_dir,
                "box_high": box_high,
                "box_low": box_low,
                "box_pct": box_pct,
                "last_1h_ts": bar_1h_ts,
                "bars_waited": 0,
            }
        elif symbol in self.retest_watch:
            rw = self.retest_watch[symbol]
            if bar_1h_ts > rw["last_1h_ts"]:
                rw["bars_waited"] += 1
                rw["last_1h_ts"] = bar_1h_ts
            if rw["bars_waited"] > 6:
                del self.retest_watch[symbol]
            else:
                tol = 0.4 * atr_1h
                if rw["direction"] == "LONG" and float(c1h["low"]) <= rw["box_high"] + tol and close_1h > rw["box_high"] and close_1h > float(c1h["open"]):
                    retest_confirmed = True
                    is_bullish_brk = True
                    box_high, box_low, box_pct = rw["box_high"], rw["box_low"], rw["box_pct"]
                elif rw["direction"] == "SHORT" and float(c1h["high"]) >= rw["box_low"] - tol and close_1h < rw["box_low"] and close_1h < float(c1h["open"]):
                    retest_confirmed = True
                    is_bearish_brk = True
                    box_high, box_low, box_pct = rw["box_high"], rw["box_low"], rw["box_pct"]

        squeeze_info = None
        if not (is_bullish_brk or is_bearish_brk) and 0.60 <= box_pct <= 3.80:
            squeeze_info = {
                "symbol": symbol,
                "price": round(close_1h, 6),
                "box_high": round(box_high, 6),
                "box_low": round(box_low, 6),
                "box_pct": round(box_pct, 2),
                "vol_surge": round(vol_surge, 2),
                "disp_pct": round(disp * 100.0, 1),
                "htf_bias": htf_bias,
                "compressed": bool(compressed),
            }
            return None, squeeze_info

        if not (is_bullish_brk or is_bearish_brk):
            return None, None

        direction = "LONG" if is_bullish_brk else "SHORT"
        book = self.client.fetch_book_quality(symbol)
        if not book["spread_ok"]:
            return None, squeeze_info

        oi_fund = self.client.fetch_oi_and_funding(symbol)
        oi_confirm = bool(oi_fund["oi_available"] and oi_fund["oi_change_pct"] is not None and oi_fund["oi_change_pct"] > 0.5)

        qty_prec, price_prec = self.client.get_symbol_precision(symbol)
        cur_price = close_1h
        if direction == "LONG":
            raw_sl = max(box_low * 0.998, cur_price * 0.985)
            sl_dist = cur_price - raw_sl
        else:
            raw_sl = min(box_high * 1.002, cur_price * 1.015)
            sl_dist = raw_sl - cur_price

        sl_dist_pct = (sl_dist / cur_price) * 100.0 if cur_price > 0 else 0.0
        if sl_dist_pct < 0.80:
            sl_dist_pct = 0.90
            raw_sl = cur_price * (0.991 if direction == "LONG" else 1.009)
            sl_dist = abs(cur_price - raw_sl)
        atr_valid = 0.60 <= sl_dist_pct <= 2.40
        if not atr_valid:
            return None, squeeze_info

        # Engine 2 Scorecard (0-100) from Blueprint Page 4
        pts_sq = 15 if box_pct <= 2.5 else 11
        pts_disp = 15 if disp >= 0.65 else 11
        pts_vol = 15 if vol_surge >= 2.0 else (12 if vol_surge >= 1.5 else 9)
        pts_1h = 15 if ((direction == "LONG" and htf_bias == "BULLISH") or (direction == "SHORT" and htf_bias == "BEARISH")) else 5
        pts_oi = 10 if oi_confirm else (5 if not oi_fund["oi_available"] else 2)
        pts_retest = 20 if retest_confirmed else 10
        pts_spread = 5 if book["spread_ok"] else 0
        pts_atr = 5 if atr_valid else 0

        score_components = {
            "4H_squeeze": pts_sq,
            "breakout_displacement": pts_disp,
            "volume_surge": pts_vol,
            "1H_EMA_alignment": pts_1h,
            "OI_confirmation": pts_oi,
            "retest_confirmation": pts_retest,
            "spread_liquidity": pts_spread,
            "ATR_validity": pts_atr,
        }
        quality_score = min(100, sum(score_components.values()))
        grade = _grade_from_score(quality_score)

        sl_price = round(raw_sl, price_prec)
        if direction == "LONG":
            tp1_price = round(cur_price + 1.8 * sl_dist, price_prec)
            tp2_price = round(cur_price + 3.5 * sl_dist, price_prec)
        else:
            tp1_price = round(cur_price - 1.8 * sl_dist, price_prec)
            tp2_price = round(cur_price - 3.5 * sl_dist, price_prec)
        target_move = round(abs(tp2_price - cur_price) / cur_price * 100.0, 2)

        sig_id = f"{symbol}_{direction}_ENGINE_2_BREAKOUT_{bar_1h_ts}"
        return CandidateSignal(
            signal_id=sig_id,
            symbol=symbol,
            direction=direction,
            engine="ENGINE_2_BREAKOUT",
            module="ENGINE 2 (INSTITUTIONAL BREAKOUT)",
            entry_price=round(cur_price, price_prec),
            current_price=round(cur_price, price_prec),
            sl_price=sl_price,
            tp1_price=tp1_price,
            tp2_price=tp2_price,
            target_move_pct=target_move,
            sl_dist_pct=round(sl_dist_pct, 2),
            rr_ratio=3.5,
            quality_score=quality_score,
            quality_grade=grade,
            score_components=score_components,
            trigger_type="RETEST_CONFIRMED" if retest_confirmed else "BREAKOUT_TRIGGER",
            vol_surge=round(vol_surge, 2),
            box_pct=round(box_pct, 2),
            disp_pct=round(disp * 100.0, 1),
            htf_bias=htf_bias,
            reason=(
                f"Breakout {direction}: 4H Squeeze {box_pct:.2f}% | Vol {vol_surge:.2f}x | "
                f"Disp {disp*100:.0f}% | Retest={'Confirmed' if retest_confirmed else 'Momentum'}"
            ),
            detected_timestamp=time.time(),
            spread_ok=book["spread_ok"],
            atr_valid=atr_valid,
        ), squeeze_info
