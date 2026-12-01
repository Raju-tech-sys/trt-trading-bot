"""
T.R Technology — Pro Trader V10 Early Accumulation + Pre-Breakout Detection System (Final V2)
Separate intelligence module (analysis & ranked discovery only — no direct order execution).

Key V2 Principles:
- Spot-first accumulation evidence + USDT-M Futures positioning context
- BTC-Aware, NOT BTC-Dependent (discovers independent altcoin strength even when BTC is sideways/bearish)
- Two separate 0-100 scores: Accumulation Score & Pre-Breakout Score
- False-positive protection: Futures-led downgrade, crowded funding flag, already-extended filter, stale/missing feed safety
- Lifecycle states: PRE-BREAKOUT, ACCUMULATION WATCH, BREAKOUT CONFIRMED, MONITOR, INVALIDATED
"""
import json
import os
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import requests

from v10_data import BinanceV10Client, compute_v10_indicators
from v10_regime import RegimeAssessment


SPOT_BASE_URL = "https://api.binance.com"


class PreBreakoutDetector:
    """Scans Spot + USDT-M Futures to rank early accumulation & pre-breakout candidates."""

    def __init__(self, futures_client: BinanceV10Client):
        self.fut_client = futures_client
        self.spot_session = requests.Session()
        self.spot_session.headers.update({"User-Agent": "TRT-PreBreakout-V2"})
        self._spot_tickers_cache: Tuple[float, Dict[str, Dict]] = (0.0, {})
        self._spot_kline_cache: Dict[str, Tuple[float, pd.DataFrame]] = {}
        self._last_scan_ts: float = 0.0
        self._last_result: Dict = {
            "updated_at": None,
            "btc_context": {},
            "candidates": [],
            "scanned_count": 0,
        }

    def _fetch_spot_tickers(self, ttl: float = 180.0) -> Dict[str, Dict]:
        now = time.time()
        if (now - self._spot_tickers_cache[0]) < ttl and self._spot_tickers_cache[1]:
            return self._spot_tickers_cache[1]
        try:
            r = self.spot_session.get(f"{SPOT_BASE_URL}/api/v3/ticker/24hr", timeout=8)
            if r.status_code == 200 and isinstance(r.json(), list):
                out = {}
                for t in r.json():
                    sym = t.get("symbol", "")
                    if sym.endswith("USDT"):
                        out[sym] = {
                            "quote_vol": float(t.get("quoteVolume", 0)),
                            "change_pct": float(t.get("priceChangePercent", 0)),
                            "last_price": float(t.get("lastPrice", 0)),
                        }
                self._spot_tickers_cache = (now, out)
                return out
        except Exception:
            pass
        return self._spot_tickers_cache[1]

    def _fetch_spot_klines(self, symbol: str, interval: str = "15m", limit: int = 40, ttl: float = 180.0) -> pd.DataFrame:
        key = f"{symbol}_{interval}_{limit}"
        now = time.time()
        cached = self._spot_kline_cache.get(key)
        if cached and (now - cached[0]) < ttl:
            return cached[1]
        try:
            r = self.spot_session.get(
                f"{SPOT_BASE_URL}/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
                timeout=5,
            )
            if r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) >= 22:
                df = pd.DataFrame(r.json(), columns=[
                    "open_time", "open", "high", "low", "close", "volume",
                    "close_time", "quote_volume", "trades", "taker_buy_base",
                    "taker_buy_quote", "ignore",
                ])
                for c in ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_base"]:
                    df[c] = df[c].astype(float)
                completed = df.iloc[:-1].reset_index(drop=True)
                enriched = compute_v10_indicators(completed)
                self._spot_kline_cache[key] = (now, enriched)
                return enriched
        except Exception:
            pass
        return pd.DataFrame()

    @staticmethod
    def _classify_score(score: int) -> str:
        if score >= 85:
            return "Priority Watch"
        if score >= 75:
            return "Candidate"
        if score >= 60:
            return "Monitor"
        return "Ignore"

    def _analyze_candidate(
        self,
        symbol: str,
        spot_info: Optional[Dict],
        fut_info: Dict,
        btc_1h: pd.DataFrame,
        regime: RegimeAssessment,
    ) -> Optional[Dict]:
        # Hard Liquidity & Already-Extended Check
        fut_vol = fut_info["volume_usd"]
        change_24h = fut_info["change"]
        if fut_vol < 5_000_000:
            return None

        book = self.fut_client.fetch_book_quality(symbol, max_spread_pct=0.25)
        if not book["spread_ok"]:
            return None

        # Fetch completed Futures 15m & 1h candles
        fut_15m = self.fut_client.fetch_klines(symbol, "15m", limit=48, cache_ttl=120.0)
        fut_1h = self.fut_client.fetch_klines(symbol, "1h", limit=48, cache_ttl=120.0)
        if fut_15m.empty or fut_1h.empty or len(fut_15m) < 25 or len(fut_1h) < 25:
            return None

        # Fetch Spot 15m candles (primary accumulation evidence)
        spot_15m = self._fetch_spot_klines(symbol, "15m", limit=48, ttl=180.0) if spot_info else pd.DataFrame()
        spot_available = not spot_15m.empty and len(spot_15m) >= 25

        risk_flags: List[str] = []
        if not spot_available:
            risk_flags.append("NO_SPOT_FEED")
        if abs(change_24h) >= 12.0:
            risk_flags.append("ALREADY_EXTENDED")
        if regime.btc_trend == "BEARISH":
            risk_flags.append("BTC_BEARISH_CONTEXT")
        if regime.regime == "HIGH_VOLATILITY":
            risk_flags.append("BTC_SHOCK")

        # ─── 1. SPOT ACCUMULATION METRICS (Section 4 & 8A) ───
        spot_cvd_pos = False
        spot_cvd_improving = False
        spot_buy_share = 0.50
        spot_rvol = 1.0
        large_spot_bars = 0
        absorption_bars = 0

        if spot_available:
            recent_s = spot_15m.tail(8)
            base_s = spot_15m.iloc[-28:-8]
            s_delta = recent_s["cvd_delta"]
            spot_cvd_pos = float(s_delta.sum()) > 0
            spot_cvd_improving = float(s_delta.tail(4).sum()) > float(s_delta.head(4).sum())

            tot_vol_s = float(recent_s["volume"].sum())
            tb_vol_s = float(recent_s["taker_buy_base"].sum())
            spot_buy_share = (tb_vol_s / tot_vol_s) if tot_vol_s > 0 else 0.50

            avg_s_vol = float(base_s["quote_volume"].mean()) if not base_s.empty else 1.0
            curr_s_vol = float(recent_s["quote_volume"].tail(4).mean())
            spot_rvol = (curr_s_vol / avg_s_vol) if avg_s_vol > 0 else 1.0

            # Repeated large aggressive Spot bars (>= 1.6x baseline quote volume & bullish close)
            if avg_s_vol > 0:
                large_spot_bars = int(((recent_s["quote_volume"] >= 1.6 * avg_s_vol) & (recent_s["close"] >= recent_s["open"])).sum())

            # Absorption evidence: lower wick >= 35% of range while close holds/recovers on above-avg vol
            for _, row in recent_s.iterrows():
                rng = float(row["high"] - row["low"])
                if rng > 0:
                    lower_wick = (min(float(row["open"]), float(row["close"])) - float(row["low"])) / rng
                    if lower_wick >= 0.35 and float(row["close"]) >= float(row["open"]) * 0.999 and float(row["quote_volume"]) >= avg_s_vol * 0.9:
                        absorption_bars += 1

        # ─── 2. FUTURES INTELLIGENCE (Section 5) ───
        recent_f = fut_15m.tail(8)
        fut_cvd_pos = float(recent_f["cvd_delta"].sum()) > 0
        oi_fund = self.fut_client.fetch_oi_and_funding(symbol)
        oi_chg = oi_fund.get("oi_change_pct")
        funding = oi_fund.get("funding_rate")
        crowded_longs = bool(funding is not None and funding > 0.0005)
        if crowded_longs:
            risk_flags.append("CROWDED_FUNDING")

        # Flow classification
        if spot_available and spot_cvd_pos and fut_cvd_pos:
            flow_type = "DUAL_MARKET"
        elif spot_available and spot_cvd_pos:
            flow_type = "SPOT_LED"
        elif fut_cvd_pos and (not spot_available or not spot_cvd_pos):
            flow_type = "FUTURES_LED"
            risk_flags.append("FUTURES_LED")
        else:
            flow_type = "MIXED"

        # ─── 3. PRE-BREAKOUT STRUCTURE (Section 6) ───
        box_df = fut_15m.iloc[-20:-1]
        curr_bar = fut_15m.iloc[-1]
        res_level = float(box_df["high"].max())
        sup_level = float(box_df["low"].min())
        cur_price = float(curr_bar["close"])
        mid_box = (res_level + sup_level) / 2.0
        range_pct = ((res_level - sup_level) / mid_box * 100.0) if mid_box > 0 else 99.0

        # Volatility compression: ATR percentile & BBWidth
        atr_pct_now = float(curr_bar["atr_pct"])
        atr_series = fut_15m["atr_pct"].dropna().tail(40)
        atr_pct_rank = float((atr_series < atr_pct_now).mean() * 100.0) if len(atr_series) >= 10 else 50.0
        bbw_now = float(curr_bar["bb_width_pct"])
        compressed = (range_pct <= 4.2) and (atr_pct_rank <= 55.0 or bbw_now <= 4.0)

        # Resistance pressure: number of recent bars testing upper 25% of range
        upper_zone = sup_level + 0.75 * (res_level - sup_level)
        res_tests = int((fut_15m.tail(10)["high"] >= upper_zone).sum())
        dist_to_res_pct = ((res_level - cur_price) / cur_price * 100.0) if cur_price > 0 else 99.0

        # Higher lows on 15m (last 6 bars low > prior 10 bars low)
        recent_low_6 = float(fut_15m.iloc[-6:]["low"].min())
        prior_low_10 = float(fut_15m.iloc[-16:-6]["low"].min())
        higher_lows = recent_low_6 > prior_low_10

        # Breakout room (1H resistance above current range)
        h1_high = float(fut_1h.tail(36)["high"].max())
        room_pct = ((h1_high - res_level) / res_level * 100.0) if res_level > 0 else 0.0
        if room_pct < 0.8:
            room_pct = max(1.5, range_pct * 1.2)

        # ─── 4. BTC INDEPENDENCE & RELATIVE STRENGTH (Section 7) ───
        btc_corr = 0.5
        alt_btc_outperf = 0.0
        if not btc_1h.empty and len(btc_1h) >= 20 and len(fut_1h) >= 20:
            alt_ret = fut_1h["close"].pct_change().dropna().tail(20)
            btc_ret = btc_1h["close"].pct_change().dropna().tail(20)
            n = min(len(alt_ret), len(btc_ret))
            if n >= 10:
                corr_val = float(np.corrcoef(alt_ret.tail(n), btc_ret.tail(n))[0, 1])
                if not np.isnan(corr_val):
                    btc_corr = round(corr_val, 2)
                alt_cum = float((fut_1h["close"].iloc[-1] / fut_1h["close"].iloc[-n] - 1.0) * 100.0)
                btc_cum = float((btc_1h["close"].iloc[-1] / btc_1h["close"].iloc[-n] - 1.0) * 100.0)
                alt_btc_outperf = round(alt_cum - btc_cum, 2)

        btc_independent = alt_btc_outperf > 0.8 and (regime.btc_trend in ("BEARISH", "NEUTRAL") or btc_corr < 0.55)

        # ─── 5. TWO SEPARATE 100-POINT SCORES (Section 8) ───
        # A. Accumulation Score (0-100)
        acc_spot_cvd = 20 if (spot_available and spot_cvd_pos and spot_buy_share >= 0.52) else (12 if (spot_available and spot_cvd_improving) else 0)
        acc_spot_rvol = 15 if (spot_available and spot_rvol >= 1.35) else (9 if (spot_available and spot_rvol >= 1.10) else 0)
        acc_large = 10 if large_spot_bars >= 2 else (5 if large_spot_bars == 1 else 0)
        acc_absorb = 15 if absorption_bars >= 2 else (8 if absorption_bars == 1 else 0)
        acc_fut_cvd = 10 if fut_cvd_pos else 3
        acc_oi = 10 if (oi_chg is not None and oi_chg > 0.5) else (4 if oi_chg is None else 2)
        acc_fund = 5 if not crowded_longs else 1
        acc_agree = 10 if flow_type == "DUAL_MARKET" else (7 if flow_type == "SPOT_LED" else 2)
        acc_rs = 5 if alt_btc_outperf > 0.5 else 2
        accum_score = min(100, acc_spot_cvd + acc_spot_rvol + acc_large + acc_absorb + acc_fut_cvd + acc_oi + acc_fund + acc_agree + acc_rs)
        if flow_type == "FUTURES_LED":
            accum_score = min(accum_score, 68)  # Spec rule: Futures-only cannot get highest accumulation confidence

        # B. Pre-Breakout Score (0-100)
        pb_comp = 20 if compressed else (10 if range_pct <= 5.5 else 3)
        pb_press = 20 if (res_tests >= 3 and -0.4 <= dist_to_res_pct <= 1.8) else (12 if res_tests >= 2 else 4)
        pb_hl = 15 if higher_lows else 4
        pb_liq = 10 if book["imbalance"] >= 0.05 else 6
        pb_spot_exp = 10 if (spot_available and spot_rvol >= 1.2 and dist_to_res_pct <= 2.0) else (4 if spot_available else 0)
        pb_confirm = 15 if flow_type == "DUAL_MARKET" else (11 if flow_type == "SPOT_LED" else 5)
        pb_btc_ind = 5 if (btc_independent or alt_btc_outperf > 0.5) else 2
        pb_room = 5 if room_pct >= 2.0 else 2
        prebo_score = min(100, pb_comp + pb_press + pb_hl + pb_liq + pb_spot_exp + pb_confirm + pb_btc_ind + pb_room)

        if "ALREADY_EXTENDED" in risk_flags:
            prebo_score = max(0, prebo_score - 20)

        # Lifecycle state
        if "ALREADY_EXTENDED" in risk_flags:
            state = "INVALIDATED"
        elif cur_price > res_level and spot_cvd_pos and spot_rvol >= 1.25:
            state = "BREAKOUT CONFIRMED"
        elif prebo_score >= 75 and compressed and higher_lows:
            state = "PRE-BREAKOUT"
        elif accum_score >= 75:
            state = "ACCUMULATION WATCH"
        elif max(accum_score, prebo_score) >= 60:
            state = "MONITOR"
        else:
            return None

        _, price_prec = self.fut_client.get_symbol_precision(symbol)

        # Tradeable Plan: Buy Price, Structural SL, and Future Prediction TP1 (1.8R) / TP2 (3.5R)
        is_tradeable = bool(prebo_score >= 75 or accum_score >= 75 or state in ("PRE-BREAKOUT", "BREAKOUT CONFIRMED", "ACCUMULATION WATCH"))
        buy_price = round(cur_price if state == "BREAKOUT CONFIRMED" else (res_level * 1.001), price_prec)
        raw_sl = max(sup_level * 0.998, buy_price * 0.985)
        if buy_price > 0 and ((buy_price - raw_sl) / buy_price * 100.0) < 0.80:
            raw_sl = buy_price * 0.991
        sl_price = round(raw_sl, price_prec)
        sl_dist = max(abs(buy_price - sl_price), buy_price * 0.008)
        tp1_price = round(buy_price + (1.8 * sl_dist), price_prec)
        tp2_price = round(buy_price + (3.5 * sl_dist), price_prec)
        tp1_pct = round(((tp1_price - buy_price) / buy_price) * 100.0, 2) if buy_price > 0 else 0.0
        tp2_pct = round(((tp2_price - buy_price) / buy_price) * 100.0, 2) if buy_price > 0 else 0.0

        evidence_parts = [
            f"Flow: {flow_type.replace('_', '-')}",
            f"Spot RVol {spot_rvol:.2f}x" if spot_available else "Spot: N/A",
            f"Range {range_pct:.2f}%",
            f"ResTests {res_tests}",
            "HigherLows" if higher_lows else "FlatLows",
            f"ALT/BTC {alt_btc_outperf:+.1f}%",
        ]

        return {
            "symbol": symbol,
            "state": state,
            "accumulation_score": int(accum_score),
            "pre_breakout_score": int(prebo_score),
            "accum_class": self._classify_score(accum_score),
            "prebo_class": self._classify_score(prebo_score),
            "combined_rank_score": int(round(0.45 * accum_score + 0.55 * prebo_score)),
            "flow_type": flow_type,
            "spot_available": spot_available,
            "spot_rvol": round(spot_rvol, 2),
            "spot_buy_share_pct": round(spot_buy_share * 100.0, 1),
            "range_pct": round(range_pct, 2),
            "dist_to_res_pct": round(dist_to_res_pct, 2),
            "resistance": round(res_level, price_prec),
            "support": round(sup_level, price_prec),
            "current_price": round(cur_price, price_prec),
            "is_tradeable": is_tradeable,
            "buy_price": buy_price,
            "sl_price": sl_price,
            "tp1_price": tp1_price,
            "tp2_price": tp2_price,
            "tp1_pct": tp1_pct,
            "tp2_pct": tp2_pct,
            "breakout_room_pct": round(room_pct, 2),
            "higher_lows": higher_lows,
            "compressed": compressed,
            "btc_corr": btc_corr,
            "alt_btc_outperf_pct": alt_btc_outperf,
            "btc_independent": btc_independent,
            "spread_pct": book["spread_pct"],
            "risk_flags": risk_flags,
            "evidence": " · ".join(evidence_parts),
            "updated_at": datetime.now(timezone.utc).strftime("%H:%M:%S UTC"),
        }

    def scan(self, regime: RegimeAssessment, btc_1h: pd.DataFrame, force: bool = False) -> Dict:
        now = time.time()
        if not force and (now - self._last_scan_ts) < 180.0 and self._last_result.get("candidates"):
            return self._last_result

        spot_tickers = self._fetch_spot_tickers(ttl=180.0)
        fut_tickers = self.fut_client.fetch_24h_tickers()

        # Broad liquidity-qualified universe (filter out >12% already-pumped coins so we catch BEFORE pump)
        eligible = []
        for t in fut_tickers:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT") or sym == "BTCUSDT":
                continue
            if self.fut_client.testnet and sym not in self.fut_client.testnet_symbols:
                continue
            qvol = float(t.get("quoteVolume", 0))
            chg = float(t.get("priceChangePercent", 0))
            if qvol < 5_000_000:
                continue
            if abs(chg) > 12.0:
                continue
            spot_info = spot_tickers.get(sym)
            if spot_info and spot_info["quote_vol"] < 3_000_000:
                continue
            eligible.append({
                "symbol": sym,
                "volume_usd": qvol,
                "change": round(chg, 2),
                "spot_info": spot_info,
            })

        # Prioritize top liquid symbols with moderate positive/consolidation activity
        eligible.sort(key=lambda x: x["volume_usd"], reverse=True)
        pool = eligible[:24]

        candidates: List[Dict] = []
        for item in pool:
            res = self._analyze_candidate(item["symbol"], item["spot_info"], item, btc_1h, regime)
            if res and res["state"] != "INVALIDATED":
                candidates.append(res)
            time.sleep(0.02)

        candidates.sort(key=lambda x: (x["pre_breakout_score"], x["accumulation_score"]), reverse=True)
        for idx, c in enumerate(candidates, start=1):
            c["rank"] = idx

        self._last_scan_ts = now
        self._last_result = {
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "btc_context": {
                "regime": regime.regime,
                "btc_trend": regime.btc_trend,
                "adx_14": regime.adx_14,
                "note": "BTC-Aware, Not BTC-Dependent (Independent altcoin strength allowed)",
            },
            "candidates": candidates[:12],
            "scanned_count": len(pool),
            "spot_feed_ok": bool(spot_tickers),
        }
        self._log_tradeable_signals(candidates)
        return self._last_result

    def _log_tradeable_signals(self, candidates: List[Dict]):
        """Persist tradeable Pre-Breakout / Accumulation signals (deduped per symbol per 4h) for success-ratio tracking."""
        tradeables = [c for c in candidates if c.get("is_tradeable")]
        if not tradeables:
            return
        hist_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "v10_prebreakout_history.json")
        history = []
        try:
            if os.path.exists(hist_path):
                with open(hist_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    history = data
        except Exception:
            history = []

        now = time.time()
        changed = False
        for c in tradeables:
            sym = c["symbol"]
            recent_same = any(
                h.get("symbol") == sym and (now - float(h.get("timestamp", 0))) < 4 * 3600
                for h in history[-60:]
            )
            if recent_same:
                continue
            history.append({
                "timestamp": now,
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "symbol": sym,
                "state": c["state"],
                "accumulation_score": c["accumulation_score"],
                "pre_breakout_score": c["pre_breakout_score"],
                "flow_type": c["flow_type"],
                "current_price": c["current_price"],
                "buy_price": c["buy_price"],
                "sl_price": c["sl_price"],
                "tp1_price": c["tp1_price"],
                "tp2_price": c["tp2_price"],
            })
            changed = True

        if changed:
            history = history[-500:]
            try:
                tmp = hist_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(history, f, indent=2)
                os.replace(tmp, hist_path)
            except Exception:
                pass
