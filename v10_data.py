"""
T.R Technology — Pro Trader V10 Market Data & Institutional Intelligence Layer
Provides:
- Rate-limited, retry-safe Binance Futures REST client (Testnet & Mainnet)
- Completed-candle OHLCV validation + technical indicators (EMA20/50, RSI, ATR, ADX, BBWidth, CVD)
- Order book spread & depth imbalance checks (with safe fallback)
- Open Interest & Funding Rate context (never silently positive if missing)
- BTC trend & Relative Strength calculation
"""
import os
import time
import hmac
import hashlib
import uuid
import requests
import numpy as np
import pandas as pd
from urllib.parse import urlencode
from typing import Dict, List, Optional, Tuple


def compute_v10_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute EMA20, EMA50, RSI14, ATR14, ADX14, BBWidth, and CVD on completed candles."""
    if df is None or df.empty or len(df) < 20:
        return pd.DataFrame() if df is None else df

    out = df.copy()
    close = out["close"]
    high = out["high"]
    low = out["low"]

    out["ema_20"] = close.ewm(span=20, adjust=False).mean()
    out["ema_50"] = close.ewm(span=50, adjust=False).mean()

    # RSI(14)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi_14"] = (100 - (100 / (1 + rs))).fillna(50.0)

    # ATR(14)
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    out["atr_14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    out["atr_pct"] = (out["atr_14"] / close.replace(0, np.nan)) * 100.0

    # ADX(14)
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_safe = out["atr_14"].replace(0, np.nan)
    plus_di = 100 * pd.Series(plus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    minus_di = 100 * pd.Series(minus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)).fillna(0.0)
    out["adx_14"] = dx.ewm(alpha=1 / 14, adjust=False).mean().fillna(20.0)

    # Bollinger Band Width (20, 2)
    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    out["bb_width_pct"] = ((4 * std20) / sma20.replace(0, np.nan) * 100.0).fillna(0.0)

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["macd"] = ema12 - ema26
    out["macd_signal"] = out["macd"].ewm(span=9, adjust=False).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    # CVD proxy from taker_buy_base
    if "taker_buy_base" in out.columns:
        tb = out["taker_buy_base"].astype(float)
        vol = out["volume"].astype(float)
        bar_delta = (2.0 * tb) - vol
        out["cvd_delta"] = bar_delta
        out["cvd"] = bar_delta.cumsum()
    else:
        out["cvd_delta"] = 0.0
        out["cvd"] = 0.0

    return out


class BinanceV10Client:
    """Resilient Binance Futures REST Client with retries, rate-limit safety, and idempotent order IDs."""

    def __init__(self, api_key: str, api_secret: str, testnet: bool = True):
        self.api_key = api_key
        self.api_secret = api_secret.encode("utf-8") if isinstance(api_secret, str) else api_secret
        self.testnet = testnet
        self.base_url = "https://testnet.binancefuture.com" if testnet else "https://fapi.binance.com"
        self.session = requests.Session()
        self.session.headers.update({"X-MBX-APIKEY": self.api_key, "User-Agent": "TRT-ProTrader-V10"})
        proxy = os.environ.get("BINANCE_PROXY", "").strip()
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}

        self.symbol_info: Dict[str, Tuple[int, int, float, float]] = {}
        self.testnet_symbols: set = set()
        self._last_info_refresh = 0.0
        self._kline_cache: Dict[str, Tuple[float, pd.DataFrame]] = {}
        self._refresh_exchange_info()

    def _sign(self, params: dict) -> str:
        p = dict(params)
        p["timestamp"] = int(time.time() * 1000)
        p.setdefault("recvWindow", 5000)
        qs = urlencode(p)
        sig = hmac.new(self.api_secret, qs.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{qs}&signature={sig}"

    def _request_with_retry(self, method: str, url: str, headers: dict = None, timeout: int = 8, retries: int = 2):
        last_err = None
        for attempt in range(retries + 1):
            try:
                if method == "GET":
                    r = self.session.get(url, headers=headers, timeout=timeout)
                elif method == "POST":
                    r = self.session.post(url, headers=headers, timeout=timeout)
                elif method == "DELETE":
                    r = self.session.delete(url, headers=headers, timeout=timeout)
                else:
                    raise ValueError(f"Unsupported HTTP method: {method}")

                if r.status_code in (429, 418):
                    wait_s = 1.5 * (attempt + 1)
                    time.sleep(wait_s)
                    continue
                return r.json()
            except Exception as e:
                last_err = e
                time.sleep(0.4 * (attempt + 1))
        raise RuntimeError(f"API request failed after retries ({url}): {last_err}")

    def _refresh_exchange_info(self):
        now = time.time()
        if now - self._last_info_refresh < 1800 and self.symbol_info:
            return
        try:
            data = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/exchangeInfo", timeout=10)
            for s in data.get("symbols", []):
                sym = s.get("symbol", "")
                if s.get("status") != "TRADING" or s.get("quoteAsset") != "USDT":
                    continue
                qty_prec = int(s.get("quantityPrecision", 3))
                price_prec = int(s.get("pricePrecision", 2))
                min_qty = 0.001
                min_notional = 5.0
                for f in s.get("filters", []):
                    if f.get("filterType") == "LOT_SIZE":
                        min_qty = float(f.get("minQty", min_qty))
                    elif f.get("filterType") == "MIN_NOTIONAL":
                        min_notional = float(f.get("notional", min_notional))
                self.symbol_info[sym] = (qty_prec, price_prec, min_qty, min_notional)
                self.testnet_symbols.add(sym)
            self._last_info_refresh = now
        except Exception as e:
            print(f"[V10 DATA] exchangeInfo refresh warning: {e}")

    def get_symbol_precision(self, symbol: str) -> Tuple[int, int]:
        self._refresh_exchange_info()
        info = self.symbol_info.get(symbol)
        if info:
            return info[0], info[1]
        return (3, 2)

    def get_symbol_limits(self, symbol: str) -> Tuple[float, float]:
        self._refresh_exchange_info()
        info = self.symbol_info.get(symbol)
        if info:
            return info[2], info[3]
        return (0.001, 5.0)

    def get_usdt_wallet_balance(self) -> float:
        """Return actual USDT wallet balance (not multi-asset inflated margin)."""
        try:
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v2/balance?" + self._sign({}))
            if isinstance(res, list):
                for b in res:
                    if b.get("asset") == "USDT":
                        return float(b.get("balance", 0.0))
        except Exception as e:
            print(f"[V10 DATA] Balance fetch error: {e}")
        return 0.0

    def get_open_positions(self) -> List[dict]:
        try:
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v2/positionRisk?" + self._sign({}))
            if isinstance(res, list):
                return [p for p in res if float(p.get("positionAmt", 0)) != 0]
        except Exception as e:
            print(f"[V10 DATA] Positions fetch error: {e}")
        return []

    def get_open_orders(self, symbol: Optional[str] = None) -> List[dict]:
        try:
            params = {"symbol": symbol} if symbol else {}
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/openOrders?" + self._sign(params))
            return res if isinstance(res, list) else []
        except Exception:
            return []

    def get_open_algo_orders(self) -> List[dict]:
        try:
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/openAlgoOrders?" + self._sign({}))
            return res if isinstance(res, list) else []
        except Exception:
            return []

    def cancel_order(self, symbol: str, order_id: int) -> dict:
        return self._request_with_retry("DELETE", f"{self.base_url}/fapi/v1/order?" + self._sign({"symbol": symbol, "orderId": order_id}))

    def cancel_algo_order(self, algo_id: int) -> dict:
        return self._request_with_retry("DELETE", f"{self.base_url}/fapi/v1/algoOrder?" + self._sign({"algoId": algo_id}))

    def set_leverage(self, symbol: str, leverage: int):
        try:
            self._request_with_retry("POST", f"{self.base_url}/fapi/v1/leverage?" + self._sign({"symbol": symbol, "leverage": leverage}))
        except Exception:
            pass

    def set_margin_type(self, symbol: str, margin_type: str = "CROSSED"):
        try:
            self._request_with_retry("POST", f"{self.base_url}/fapi/v1/marginType?" + self._sign({"symbol": symbol, "marginType": margin_type}))
        except Exception:
            pass

    @staticmethod
    def make_client_order_id(prefix: str, symbol: str) -> str:
        short_id = uuid.uuid4().hex[:10]
        return f"v10_{prefix}_{symbol[:8]}_{short_id}"

    def place_market_order(self, symbol: str, side: str, qty: float, reduce_only: bool = False) -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": qty,
            "newClientOrderId": self.make_client_order_id("mkt", symbol),
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._request_with_retry("POST", f"{self.base_url}/fapi/v1/order?" + self._sign(params), retries=1)

    def place_stop_loss_algo(self, symbol: str, side: str, qty: float, stop_price: float) -> dict:
        params = {
            "algoType": "CONDITIONAL",
            "symbol": symbol,
            "side": side,
            "type": "STOP_MARKET",
            "triggerPrice": stop_price,
            "quantity": qty,
            "reduceOnly": "true",
            "workingType": "MARK_PRICE",
        }
        return self._request_with_retry("POST", f"{self.base_url}/fapi/v1/algoOrder?" + self._sign(params), retries=1)

    def place_take_profit_limit(self, symbol: str, side: str, qty: float, tp_price: float, tag: str = "tp") -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "LIMIT",
            "timeInForce": "GTC",
            "quantity": qty,
            "price": tp_price,
            "reduceOnly": "true",
            "newClientOrderId": self.make_client_order_id(tag, symbol),
        }
        return self._request_with_retry("POST", f"{self.base_url}/fapi/v1/order?" + self._sign(params), retries=1)

    def fetch_klines(self, symbol: str, interval: str, limit: int = 80, cache_ttl: float = 20.0) -> pd.DataFrame:
        """Fetch completed candles only (excludes active unclosed bar) with short TTL cache."""
        cache_key = f"{symbol}_{interval}_{limit}"
        now = time.time()
        cached = self._kline_cache.get(cache_key)
        if cached and (now - cached[0]) < cache_ttl:
            return cached[1]

        path = f"/fapi/v1/klines?symbol={symbol}&interval={interval}&limit={limit}"
        raw = None
        try:
            res = self._request_with_retry("GET", f"{self.base_url}{path}", timeout=5, retries=1)
            if isinstance(res, list):
                raw = res
        except Exception:
            pass

        if not raw or len(raw) < 22:
            return pd.DataFrame()

        df = pd.DataFrame(raw, columns=[
            "open_time", "open", "high", "low", "close", "volume",
            "close_time", "quote_volume", "trades", "taker_buy_base",
            "taker_buy_quote", "ignore"
        ])
        for c in ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_base"]:
            df[c] = df[c].astype(float)
        df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)

        # Exclude active candle to prevent look-ahead bias
        completed = df.iloc[:-1].reset_index(drop=True)
        enriched = compute_v10_indicators(completed)
        self._kline_cache[cache_key] = (now, enriched)
        return enriched

    def fetch_24h_tickers(self) -> List[dict]:
        try:
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/ticker/24hr", timeout=8, retries=1)
            return res if isinstance(res, list) else []
        except Exception:
            return []

    def fetch_book_quality(self, symbol: str, max_spread_pct: float = 0.25) -> Dict:
        """Check spread and top-5 order book imbalance. Missing data returns available=False."""
        try:
            res = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/depth?symbol={symbol}&limit=10", timeout=4, retries=0)
            bids = res.get("bids", [])
            asks = res.get("asks", [])
            if not bids or not asks:
                return {"available": False, "spread_ok": True, "spread_pct": 0.0, "imbalance": 0.0}
            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            mid = (best_bid + best_ask) / 2.0
            spread_pct = ((best_ask - best_bid) / mid * 100.0) if mid > 0 else 99.0
            bid_vol = sum(float(b[0]) * float(b[1]) for b in bids[:5])
            ask_vol = sum(float(a[0]) * float(a[1]) for a in asks[:5])
            total_vol = bid_vol + ask_vol
            imbalance = ((bid_vol - ask_vol) / total_vol) if total_vol > 0 else 0.0
            return {
                "available": True,
                "spread_ok": spread_pct <= max_spread_pct and bid_vol >= 2000,
                "spread_pct": round(spread_pct, 4),
                "imbalance": round(imbalance, 3),
                "top5_usd": round(total_vol, 2),
            }
        except Exception:
            return {"available": False, "spread_ok": True, "spread_pct": 0.0, "imbalance": 0.0}

    def fetch_oi_and_funding(self, symbol: str) -> Dict:
        """Fetch funding rate & Open Interest context. Missing feeds return available=False (neutral)."""
        funding_rate = None
        oi_change_pct = None
        try:
            prem = self._request_with_retry("GET", f"{self.base_url}/fapi/v1/premiumIndex?symbol={symbol}", timeout=4, retries=0)
            if isinstance(prem, dict) and "lastFundingRate" in prem:
                funding_rate = float(prem["lastFundingRate"])
        except Exception:
            pass

        try:
            oi_res = self._request_with_retry("GET", f"{self.base_url}/futures/data/openInterestHist?symbol={symbol}&period=1h&limit=4", timeout=4, retries=0)
            if isinstance(oi_res, list) and len(oi_res) >= 2:
                oi_prev = float(oi_res[0].get("sumOpenInterestValue", 0))
                oi_curr = float(oi_res[-1].get("sumOpenInterestValue", 0))
                if oi_prev > 0:
                    oi_change_pct = round(((oi_curr - oi_prev) / oi_prev) * 100.0, 2)
        except Exception:
            pass

        return {
            "funding_available": funding_rate is not None,
            "funding_rate": funding_rate,
            "oi_available": oi_change_pct is not None,
            "oi_change_pct": oi_change_pct,
        }
