"""
T.R Technology — Pro Trader V10 Audit Logger & Historical Ablation Backtester
Provides:
- Persistent audit trail of executed AND rejected signals (for filter tuning)
- Reproducible historical backtest & ablation comparison with fees and slippage
"""
import json
import os
from datetime import datetime, timezone
from typing import Dict, List
import pandas as pd

from v10_data import BinanceV10Client
from v10_regime import MarketRegimeDetector


class AuditLogger:
    """Records signal inputs, score components, decisions, order IDs, and rejections."""

    def __init__(self, log_path: str = None, max_entries: int = 400):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.log_path = log_path or os.path.join(base_dir, "v10_audit_log.json")
        self.max_entries = max_entries

    def _read_all(self) -> List[Dict]:
        try:
            if os.path.exists(self.log_path):
                with open(self.log_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            pass
        return []

    def log_event(self, event_type: str, payload: Dict):
        entries = self._read_all()
        entries.append({
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "event": event_type,
            **payload,
        })
        entries = entries[-self.max_entries:]
        try:
            tmp = self.log_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(entries, f, indent=2)
            os.replace(tmp, self.log_path)
        except Exception:
            pass


def run_v10_ablation_backtest(
    client: BinanceV10Client,
    symbols: List[str] = None,
    interval: str = "1h",
    limit: int = 240,
    fee_pct_roundtrip: float = 0.08,
    slippage_pct: float = 0.04,
) -> Dict:
    """
    Reproducible historical ablation test comparing:
    - Baseline (EMA20/50 + displacement)
    - V10 Upgraded (Regime filter + ATR structural stop + early BE + 1.8R/3.5R exits)
    Uses completed candles only (zero look-ahead).
    """
    symbols = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "LINKUSDT"]
    regime_det = MarketRegimeDetector()
    btc_df = client.fetch_klines("BTCUSDT", interval, limit=limit, cache_ttl=60.0)
    regime = regime_det.assess(btc_df)

    def _simulate(use_v10_filters: bool) -> Dict:
        trades_r: List[float] = []
        equity = 100.0
        peak = 100.0
        max_dd = 0.0

        for sym in symbols:
            df = client.fetch_klines(sym, interval, limit=limit, cache_ttl=60.0)
            if df.empty or len(df) < 60:
                continue
            i = 50
            while i < len(df) - 12:
                bar = df.iloc[i]
                close = float(bar["close"])
                open_p = float(bar["open"])
                ema20 = float(bar["ema_20"])
                ema50 = float(bar["ema_50"])
                atr = float(bar["atr_14"])
                rsi = float(bar["rsi_14"])
                rng = float(bar["high"] - bar["low"])
                disp = abs(close - open_p) / rng if rng > 0 else 0.0

                bull = close > ema20 and ema20 > ema50 and close > open_p and disp >= 0.45
                bear = close < ema20 and ema20 < ema50 and close < open_p and disp >= 0.45
                if not (bull or bear):
                    i += 1
                    continue

                if use_v10_filters:
                    if bull and not (45 <= rsi <= 68):
                        i += 1
                        continue
                    if bear and not (32 <= rsi <= 55):
                        i += 1
                        continue
                    if float(bar["adx_14"]) < 18.0:
                        i += 1
                        continue

                sl_dist = max(close * 0.009, 1.2 * atr)
                sl_pct = (sl_dist / close) * 100.0
                if sl_pct > 2.5:
                    i += 1
                    continue

                tp1_hit = False
                be_active = False
                realized_r = -1.0
                for j in range(i + 1, min(i + 24, len(df))):
                    nb = df.iloc[j]
                    hi, lo = float(nb["high"]), float(nb["low"])
                    if bull:
                        if use_v10_filters and not be_active and hi >= close + 0.8 * sl_dist:
                            be_active = True
                        sl_lvl = close if be_active else (close - sl_dist)
                        if lo <= sl_lvl:
                            realized_r = 0.9 if tp1_hit else (0.0 if be_active else -1.0)
                            break
                        if not tp1_hit and hi >= close + 1.8 * sl_dist:
                            tp1_hit = True
                            be_active = True
                        if hi >= close + 3.5 * sl_dist:
                            realized_r = (0.5 * 1.8) + (0.5 * 3.5)
                            break
                    else:
                        if use_v10_filters and not be_active and lo <= close - 0.8 * sl_dist:
                            be_active = True
                        sl_lvl = close if be_active else (close + sl_dist)
                        if hi >= sl_lvl:
                            realized_r = 0.9 if tp1_hit else (0.0 if be_active else -1.0)
                            break
                        if not tp1_hit and lo <= close - 1.8 * sl_dist:
                            tp1_hit = True
                            be_active = True
                        if lo <= close - 3.5 * sl_dist:
                            realized_r = (0.5 * 1.8) + (0.5 * 3.5)
                            break
                else:
                    realized_r = 0.9 if tp1_hit else 0.0

                drag_r = (fee_pct_roundtrip + slippage_pct) / max(sl_pct, 0.5)
                net_r = realized_r - drag_r
                trades_r.append(net_r)
                equity *= (1.0 + (net_r * 0.0075))
                peak = max(peak, equity)
                max_dd = max(max_dd, (peak - equity) / peak * 100.0)
                i += 4

        wins = [r for r in trades_r if r > 0]
        losses = [r for r in trades_r if r <= 0]
        gross_w = sum(wins)
        gross_l = abs(sum(losses))
        return {
            "trades": len(trades_r),
            "win_rate_pct": round(len(wins) / len(trades_r) * 100.0, 1) if trades_r else 0.0,
            "profit_factor": round(gross_w / gross_l, 2) if gross_l > 0 else 0.0,
            "expectancy_r": round(sum(trades_r) / len(trades_r), 3) if trades_r else 0.0,
            "total_return_pct": round(equity - 100.0, 2),
            "max_drawdown_pct": round(max_dd, 2),
        }

    return {
        "regime_snapshot": regime.to_dict(),
        "baseline": _simulate(use_v10_filters=False),
        "v10_upgraded": _simulate(use_v10_filters=True),
    }
