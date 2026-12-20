"""
T.R Technology — Real-Time Negative Funding Rate Radar Engine
Continuously scans all Binance USDT-M Perpetual contracts every 5 seconds,
detects coins flipping negative, tracks deepening negative ratios, and ranks
active deepening & extreme negative funding coins serially at the top.
"""
import os
import time
import threading
from collections import deque
from typing import Dict, List, Optional
import requests


class NegativeFundingRadar:
    """Thread-safe continuous scanner for negative funding rates on Binance Futures."""

    MAINNET_FAPI = "https://fapi.binance.com"
    TESTNET_FAPI = "https://testnet.binancefuture.com"

    def __init__(self, scan_interval: float = 5.0, proxy: str = ""):
        self.scan_interval = scan_interval
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "TRT-Negative-Funding-Radar/1.0"})
        if proxy:
            self._session.proxies = {"http": proxy, "https": proxy}

        self._started = False
        self._thread: Optional[threading.Thread] = None

        # Scanner telemetry
        self.scan_count: int = 0
        self.last_scan_ts: float = 0.0
        self.last_error: Optional[str] = None
        self.source_url: str = self.MAINNET_FAPI
        self.total_usdt_pairs: int = 0

        # Per-symbol tracking
        self._prev_rates: Dict[str, float] = {}          # symbol -> last rate_pct
        self._history: Dict[str, deque] = {}             # symbol -> deque[(ts, rate_pct)]
        self._first_neg_ts: Dict[str, float] = {}        # symbol -> ts when it flipped negative
        self._deepening_streak: Dict[str, int] = {}      # symbol -> consecutive deepening scans

        # Live event feed (newest first)
        self._events: deque = deque(maxlen=50)

        # Latest computed snapshot
        self._latest_snapshot: dict = {
            "status": "INITIALIZING",
            "scan_count": 0,
            "scan_interval_s": self.scan_interval,
            "last_scan_utc": None,
            "last_scan_ts": 0,
            "total_usdt_pairs": 0,
            "negative_count": 0,
            "deepening_count": 0,
            "new_negative_count": 0,
            "source": "Binance Futures",
            "items": [],
            "events": [],
        }

    def start(self):
        """Start the background scanning daemon thread (idempotent)."""
        with self._lock:
            if self._started and self._thread and self._thread.is_alive():
                return
            self._started = True
            self._thread = threading.Thread(
                target=self._run_loop,
                name="NegativeFundingRadarThread",
                daemon=True,
            )
            self._thread.start()

    def _run_loop(self):
        while True:
            try:
                self.scan_once()
            except Exception as e:
                with self._lock:
                    self.last_error = str(e)
            time.sleep(self.scan_interval)

    def _fetch_market_data(self):
        """Fetch premiumIndex and 24hr ticker from Binance Futures (mainnet with testnet fallback)."""
        for base in (self.MAINNET_FAPI, self.TESTNET_FAPI):
            try:
                r_prem = self._session.get(f"{base}/fapi/v1/premiumIndex", timeout=6)
                if r_prem.status_code in (418, 429):
                    self.scan_interval = min(60.0, max(30.0, self.scan_interval * 2.0))
                    continue
                prem_data = r_prem.json()
                if not isinstance(prem_data, list):
                    continue

                ticker_map = {}
                try:
                    r_tick = self._session.get(f"{base}/fapi/v1/ticker/24hr", timeout=6)
                    tick_data = r_tick.json()
                    if isinstance(tick_data, list):
                        ticker_map = {t.get("symbol"): t for t in tick_data if t.get("symbol")}
                except Exception:
                    pass

                return base, prem_data, ticker_map
            except Exception:
                continue
        raise RuntimeError("Unable to reach Binance Futures premiumIndex API")

    @staticmethod
    def _format_countdown(next_ms: int, now_ms: int) -> str:
        diff_s = max(0, int((next_ms - now_ms) / 1000))
        hrs = diff_s // 3600
        mins = (diff_s % 3600) // 60
        secs = diff_s % 60
        return f"{hrs:02d}h {mins:02d}m {secs:02d}s"

    def scan_once(self) -> dict:
        """Perform one full universe scan for negative funding rates and update rankings."""
        now_ts = time.time()
        now_ms = int(now_ts * 1000)
        now_utc = time.strftime("%H:%M:%S UTC", time.gmtime(now_ts))

        base, prem_data, ticker_map = self._fetch_market_data()

        usdt_items = [x for x in prem_data if str(x.get("symbol", "")).endswith("USDT")]
        is_baseline = (self.scan_count == 0)

        neg_rows: List[dict] = []
        new_events: List[dict] = []
        current_rates: Dict[str, float] = {}

        for x in usdt_items:
            sym = x["symbol"]
            try:
                rate_raw = float(x.get("lastFundingRate", 0.0))
            except (TypeError, ValueError):
                continue

            rate_pct = rate_raw * 100.0
            current_rates[sym] = rate_pct

            # Update rolling history
            hist = self._history.get(sym)
            if hist is None:
                hist = deque(maxlen=60)
                self._history[sym] = hist
            hist.append((now_ts, rate_pct))

            prev_rate = self._prev_rates.get(sym)

            # Detect flip into negative territory
            if rate_pct < 0:
                if not is_baseline and prev_rate is not None and prev_rate >= 0:
                    self._first_neg_ts[sym] = now_ts
                    new_events.append({
                        "type": "NEW_NEGATIVE",
                        "symbol": sym,
                        "rate_pct": round(rate_pct, 4),
                        "prev_pct": round(prev_rate, 4),
                        "delta_pct": round(rate_pct - prev_rate, 4),
                        "time_utc": now_utc,
                        "ts": now_ts,
                        "msg": f"{sym} flipped NEGATIVE: {prev_rate:+.4f}% → {rate_pct:.4f}%",
                    })
                elif sym not in self._first_neg_ts and is_baseline:
                    # Baseline negative symbols don't get marked as newly flipped
                    pass

                # Compute deltas
                delta_prev = (rate_pct - prev_rate) if (prev_rate is not None) else 0.0
                # 1-minute (or oldest up to 60s) delta
                ref_rate_1m = rate_pct
                for h_ts, h_rate in hist:
                    if now_ts - h_ts <= 65.0:
                        ref_rate_1m = h_rate
                        break
                delta_1m = rate_pct - ref_rate_1m

                # Deepening = funding becoming MORE negative (delta < 0)
                prev_streak = self._deepening_streak.get(sym, 0)
                if prev_rate is not None and delta_prev < -0.00005:
                    streak = prev_streak + 1
                elif prev_rate is not None and delta_prev > 0.00005:
                    streak = 0
                else:
                    streak = prev_streak

                self._deepening_streak[sym] = streak

                if delta_prev < -0.00005 or (delta_1m < -0.0003 and delta_prev <= 0):
                    trend = "DEEPENING"
                elif delta_prev > 0.00005 or (delta_1m > 0.0003 and delta_prev >= 0):
                    trend = "EASING"
                else:
                    trend = "STEADY"

                if not is_baseline and prev_rate is not None and delta_prev <= -0.0010:
                    new_events.append({
                        "type": "DEEPENING",
                        "symbol": sym,
                        "rate_pct": round(rate_pct, 4),
                        "prev_pct": round(prev_rate, 4),
                        "delta_pct": round(delta_prev, 4),
                        "time_utc": now_utc,
                        "ts": now_ts,
                        "msg": f"{sym} negative ratio deepening: {prev_rate:.4f}% → {rate_pct:.4f}% (Δ {delta_prev:+.4f}%)",
                    })

                first_ts = self._first_neg_ts.get(sym)
                is_new = bool(first_ts and (now_ts - first_ts <= 180.0))

                mark_p = float(x.get("markPrice", 0) or 0)
                index_p = float(x.get("indexPrice", 0) or 0)
                basis_pct = ((mark_p - index_p) / index_p * 100.0) if index_p > 0 else 0.0
                next_ms = int(x.get("nextFundingTime", 0) or 0)

                tick = ticker_map.get(sym, {})
                chg_24h = float(tick.get("priceChangePercent", 0) or 0)
                vol_24h = float(tick.get("quoteVolume", 0) or 0)

                # Priority tier for Smart Serial Ranking:
                # 0 = Actively Deepening (negative ratio increasing)
                # 1 = Newly Flipped Negative
                # 2 = Steady / Easing Negative
                if trend == "DEEPENING":
                    tier = 0
                elif is_new:
                    tier = 1
                else:
                    tier = 2

                neg_rows.append({
                    "symbol": sym,
                    "rate_pct": round(rate_pct, 4),
                    "prev_rate_pct": round(prev_rate, 4) if prev_rate is not None else round(rate_pct, 4),
                    "delta_prev_pct": round(delta_prev, 4),
                    "delta_1m_pct": round(delta_1m, 4),
                    "trend": trend,
                    "deepening_streak": streak,
                    "is_new": is_new,
                    "first_neg_ts": round(first_ts, 3) if first_ts else 0,
                    "priority_tier": tier,
                    "mark_price": mark_p,
                    "index_price": index_p,
                    "basis_pct": round(basis_pct, 3),
                    "change_24h_pct": round(chg_24h, 2),
                    "volume_24h_usdt": round(vol_24h, 0),
                    "next_funding_ms": next_ms,
                    "countdown": self._format_countdown(next_ms, now_ms) if next_ms else "--",
                    "apr_pct": round(abs(rate_pct) * 3.0 * 365.0, 1),
                })
            else:
                # Reset negative tracking if funding turned >= 0
                self._first_neg_ts.pop(sym, None)
                self._deepening_streak.pop(sym, None)

        # Smart serial sort:
        # Deepening coins first (most negative -> least negative),
        # then newly flipped negative, then rest (most negative -> least negative).
        neg_rows.sort(key=lambda r: (r["priority_tier"], r["rate_pct"], -r["volume_24h_usdt"]))
        for idx, row in enumerate(neg_rows, start=1):
            row["rank"] = idx

        with self._lock:
            self._prev_rates = current_rates
            self.scan_count += 1
            self.last_scan_ts = now_ts
            self.last_error = None
            self.source_url = base
            self.total_usdt_pairs = len(usdt_items)

            for ev in new_events:
                self._events.appendleft(ev)

            deepening_cnt = sum(1 for r in neg_rows if r["trend"] == "DEEPENING")
            new_cnt = sum(1 for r in neg_rows if r["is_new"])

            self._latest_snapshot = {
                "status": "LIVE_SCANNING",
                "scan_count": self.scan_count,
                "scan_interval_s": self.scan_interval,
                "last_scan_utc": now_utc,
                "last_scan_ts": now_ts,
                "total_usdt_pairs": len(usdt_items),
                "negative_count": len(neg_rows),
                "deepening_count": deepening_cnt,
                "new_negative_count": new_cnt,
                "source": "Binance Futures Mainnet" if "fapi.binance.com" in base else "Binance Futures Testnet",
                "items": neg_rows,
                "events": list(self._events),
            }
            return self._latest_snapshot

    def get_snapshot(self) -> dict:
        """Return latest cached snapshot; trigger synchronous scan if none yet."""
        if not self._started:
            self.start()
        with self._lock:
            snap = self._latest_snapshot
            last_ts = self.last_scan_ts
        if last_ts == 0:
            try:
                return self.scan_once()
            except Exception as e:
                return {**snap, "status": "ERROR", "error": str(e)}
        return snap

    VALID_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")

    def get_symbol_funding_history(self, symbol: str, limit: int = 100, interval: str = "") -> dict:
        """Fetch Binance settlement history, live 5s radar samples, and optional OHLC klines."""
        sym = symbol.strip().upper()
        if not sym:
            return {"error": "Missing symbol"}

        # 1. Live 5s samples from in-memory rolling history
        with self._lock:
            live_hist = list(self._history.get(sym, []))
            current_item = next(
                (r for r in self._latest_snapshot.get("items", []) if r["symbol"] == sym),
                None,
            )

        live_points = [
            {
                "ts": int(ts * 1000),
                "time_label": time.strftime("%H:%M:%S", time.gmtime(ts)),
                "rate_pct": round(rate_pct, 4),
            }
            for ts, rate_pct in live_hist
        ]

        # 2. Optional OHLC Klines for timeframe view (1m, 5m, 15m, 1h, 4h, 1d)
        candles = []
        iv = interval.strip().lower()
        base_used = self.source_url or self.MAINNET_FAPI
        if iv in self.VALID_INTERVALS:
            tf_fmt = "%m/%d" if iv == "1d" else ("%m/%d %H:%M" if iv in ("1h", "4h") else "%H:%M")
            for base in (base_used, self.MAINNET_FAPI, self.TESTNET_FAPI):
                try:
                    rk = self._session.get(
                        f"{base}/fapi/v1/klines",
                        params={"symbol": sym, "interval": iv, "limit": 90},
                        timeout=6,
                    )
                    kdata = rk.json()
                    if isinstance(kdata, list) and kdata:
                        candles = [
                            {
                                "ts": int(k[0]),
                                "time_label": time.strftime(tf_fmt, time.gmtime(int(k[0]) / 1000)),
                                "open": float(k[1]),
                                "high": float(k[2]),
                                "low": float(k[3]),
                                "close": float(k[4]),
                                "volume": float(k[5]),
                            }
                            for k in kdata
                        ]
                        break
                except Exception:
                    continue

        # 3. Historical funding rate settlements from Binance Futures
        hist_points = []
        for base in (base_used, self.MAINNET_FAPI, self.TESTNET_FAPI):
            try:
                r = self._session.get(
                    f"{base}/fapi/v1/fundingRate",
                    params={"symbol": sym, "limit": min(max(limit, 10), 200)},
                    timeout=6,
                )
                data = r.json()
                if isinstance(data, list) and data:
                    hist_points = [
                        {
                            "ts": int(x.get("fundingTime", 0)),
                            "time_label": time.strftime(
                                "%m/%d %H:%M",
                                time.gmtime(int(x.get("fundingTime", 0)) / 1000),
                            ),
                            "rate_pct": round(float(x.get("fundingRate", 0)) * 100.0, 4),
                        }
                        for x in data
                    ]
                    break
            except Exception:
                continue

        # Append current live rate as latest point on settlement chart if newer
        if current_item and hist_points:
            last_hist_ts = hist_points[-1]["ts"]
            now_ms = int(time.time() * 1000)
            if now_ms - last_hist_ts > 60_000:
                hist_points.append({
                    "ts": now_ms,
                    "time_label": "LIVE NOW",
                    "rate_pct": current_item["rate_pct"],
                    "is_live": True,
                })

        return {
            "symbol": sym,
            "interval": iv if iv in self.VALID_INTERVALS else None,
            "current": current_item,
            "history": hist_points,
            "live_samples": live_points,
            "candles": candles,
        }
