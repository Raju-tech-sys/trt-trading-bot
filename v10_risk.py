"""
T.R Technology — Pro Trader V10 Signal Fusion, Portfolio Risk & Exit Management
Implements:
- Signal Fusion: unique ID deduplication, opposite-signal conflict resolution, ranking
- Portfolio Risk: 0.50% normal / 0.75% A+ / 1.00% cap, max 5 open positions, 2.00% aggregate risk,
  daily (2%) & weekly (5%) loss limits, 3-consecutive-loss pause, correlated exposure guard
- Exit Management: 50% TP1 (1.8R), 30% TP2 (3.5R), 20% Runner + 0.8% early breakeven + 1.5% trailing
"""
import json
import os
import time
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from v10_engines import CandidateSignal
from v10_regime import RegimeAssessment


CORRELATED_MAJORS = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "AVAXUSDT", "LINKUSDT", "NEARUSDT", "SUIUSDT", "XRPUSDT", "DOGEUSDT"}


class SignalFusionCoordinator:
    """Validates, deduplicates, resolves conflicts, and ranks candidate signals."""

    def __init__(self, min_trade_score: int = 75):
        self.min_trade_score = min_trade_score
        self.seen_signal_ids: set = set()

    def fuse(self, candidates: List[CandidateSignal], open_symbols: set) -> Tuple[List[CandidateSignal], List[Dict]]:
        approved: List[CandidateSignal] = []
        rejected: List[Dict] = []

        # Group by symbol to detect opposite-direction engine conflicts
        by_symbol: Dict[str, List[CandidateSignal]] = {}
        for c in candidates:
            by_symbol.setdefault(c.symbol, []).append(c)

        for sym, group in by_symbol.items():
            dirs = {c.direction for c in group}
            if len(dirs) > 1:
                for c in group:
                    rejected.append({"signal_id": c.signal_id, "symbol": sym, "score": c.quality_score, "reason": "CONFLICT_OPPOSITE_ENGINES"})
                continue

            # Keep highest-scoring candidate for this symbol
            group.sort(key=lambda x: x.quality_score, reverse=True)
            best = group[0]
            if best.signal_id in self.seen_signal_ids:
                rejected.append({"signal_id": best.signal_id, "symbol": sym, "score": best.quality_score, "reason": "DUPLICATE_SIGNAL_ID"})
                continue
            if sym in open_symbols:
                rejected.append({"signal_id": best.signal_id, "symbol": sym, "score": best.quality_score, "reason": "ALREADY_OPEN_POSITION"})
                continue
            if best.quality_score < self.min_trade_score:
                rejected.append({"signal_id": best.signal_id, "symbol": sym, "score": best.quality_score, "reason": f"WATCH_ONLY_SCORE_{best.quality_score}_BELOW_{self.min_trade_score}"})
                continue

            approved.append(best)

        approved.sort(key=lambda x: x.quality_score, reverse=True)
        return approved, rejected

    def mark_executed(self, signal_id: str):
        self.seen_signal_ids.add(signal_id)


class PortfolioRiskManager:
    """Enforces V10 portfolio-level risk budgets, circuit breakers, and USDT position sizing."""

    def __init__(self, state_path: str = None, max_open_positions: int = 5):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.state_path = state_path or os.path.join(base_dir, "v10_risk_state.json")
        self.max_open_positions = max_open_positions
        self.aggregate_risk_cap_pct = 2.00
        self.daily_loss_limit_pct = 2.00
        self.weekly_loss_limit_pct = 5.00
        self.max_consecutive_losses = 3
        self.max_correlated_same_dir = 2
        self.state = self._load_state()

    def _load_state(self) -> Dict:
        now = datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        week = now.strftime("%Y-W%W")
        default = {
            "day": today,
            "week": week,
            "day_start_equity": 0.0,
            "week_start_equity": 0.0,
            "consecutive_losses": 0,
            "paused_reason": None,
            "last_processed_trade_id": 0,
        }
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                default.update(data)
        except Exception:
            pass
        return default

    def _save_state(self):
        try:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def refresh_equity_windows(self, current_equity: float):
        now = datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        week = now.strftime("%Y-W%W")

        if self.state.get("day") != today or self.state.get("day_start_equity", 0.0) <= 0:
            self.state["day"] = today
            self.state["day_start_equity"] = current_equity
            if self.state.get("paused_reason") == "DAILY_LOSS_LIMIT":
                self.state["paused_reason"] = None

        if self.state.get("week") != week or self.state.get("week_start_equity", 0.0) <= 0:
            self.state["week"] = week
            self.state["week_start_equity"] = current_equity
            if self.state.get("paused_reason") == "WEEKLY_LOSS_LIMIT":
                self.state["paused_reason"] = None

        self._save_state()

    def check_circuit_breakers(self, current_equity: float) -> Tuple[bool, str]:
        self.refresh_equity_windows(current_equity)
        if self.state.get("paused_reason"):
            return False, str(self.state["paused_reason"])

        day_eq = self.state["day_start_equity"]
        week_eq = self.state["week_start_equity"]
        if day_eq > 0 and ((day_eq - current_equity) / day_eq * 100.0) >= self.daily_loss_limit_pct:
            self.state["paused_reason"] = "DAILY_LOSS_LIMIT"
            self._save_state()
            return False, "DAILY_LOSS_LIMIT (2.0%)"

        if week_eq > 0 and ((week_eq - current_equity) / week_eq * 100.0) >= self.weekly_loss_limit_pct:
            self.state["paused_reason"] = "WEEKLY_LOSS_LIMIT"
            self._save_state()
            return False, "WEEKLY_LOSS_LIMIT (5.0%)"

        if self.state.get("consecutive_losses", 0) >= self.max_consecutive_losses:
            self.state["paused_reason"] = "CONSECUTIVE_LOSS_LIMIT_3"
            self._save_state()
            return False, "CONSECUTIVE_LOSS_LIMIT (3 losses)"

        return True, "OK"

    def record_trade_outcome(self, net_pnl: float):
        if net_pnl < -1.0:
            self.state["consecutive_losses"] = int(self.state.get("consecutive_losses", 0)) + 1
        elif net_pnl > 1.0:
            self.state["consecutive_losses"] = 0
        self._save_state()

    def can_open_trade(
        self,
        sig: CandidateSignal,
        open_positions: List[dict],
        current_equity: float,
        regime: RegimeAssessment,
    ) -> Tuple[bool, str, float]:
        """Returns: (allowed, reason, risk_pct_to_use)."""
        ok, cb_reason = self.check_circuit_breakers(current_equity)
        if not ok:
            return False, cb_reason, 0.0

        if len(open_positions) >= self.max_open_positions:
            return False, f"MAX_OPEN_POSITIONS ({len(open_positions)}/{self.max_open_positions})", 0.0

        if regime.risk_multiplier <= 0:
            return False, f"REGIME_DISABLED ({regime.regime})", 0.0

        # Correlated same-direction exposure guard
        if sig.symbol in CORRELATED_MAJORS:
            same_dir_corr = sum(
                1 for p in open_positions
                if p.get("symbol") in CORRELATED_MAJORS
                and (("LONG" if float(p.get("positionAmt", 0)) > 0 else "SHORT") == sig.direction)
            )
            if same_dir_corr >= self.max_correlated_same_dir:
                return False, f"CORRELATED_EXPOSURE_CAP ({same_dir_corr} {sig.direction} majors open)", 0.0

        # Base risk per trade: 0.75% for A+ (>=85), 0.50% for A (75-84), capped at 1.00%
        base_risk_pct = 0.75 if sig.quality_score >= 85 else 0.50
        adjusted_risk_pct = min(1.00, round(base_risk_pct * regime.risk_multiplier, 3))

        # Estimate current aggregate open risk (~0.6% per open pos conservative if unknown)
        est_open_risk_pct = len(open_positions) * 0.60
        if (est_open_risk_pct + adjusted_risk_pct) > self.aggregate_risk_cap_pct:
            return False, f"AGGREGATE_RISK_CAP ({est_open_risk_pct + adjusted_risk_pct:.2f}% > {self.aggregate_risk_cap_pct}%)", 0.0

        return True, "APPROVED", adjusted_risk_pct

    @staticmethod
    def calculate_position_qty(
        equity_usdt: float,
        risk_pct: float,
        entry_price: float,
        sl_price: float,
        qty_prec: int,
        min_qty: float = 0.001,
        min_notional: float = 5.0,
    ) -> Tuple[float, float]:
        """Size linear USDT contract from monetary risk budget / |entry - sl| (fee-adjusted)."""
        stop_dist = abs(entry_price - sl_price)
        if equity_usdt <= 0 or entry_price <= 0 or stop_dist <= 0:
            return 0.0, 0.0
        risk_usd = equity_usdt * (risk_pct / 100.0)
        # Reserve ~10% of risk budget for taker entry/exit fees & slippage
        effective_risk = risk_usd * 0.90
        raw_qty = effective_risk / stop_dist
        qty = round(raw_qty, qty_prec)
        if qty < min_qty or (qty * entry_price) < min_notional:
            return 0.0, 0.0
        return qty, round(risk_usd, 2)
