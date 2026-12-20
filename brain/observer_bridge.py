"""Non-blocking OBSERVER bridge connecting ProTraderV10Bot to T.R Technology AI Brain."""
from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Set
import uuid

from brain.config import BrainConfig
from brain.controller import AIBrainController
from brain.events import BrainEvent, BrainEventType, ExitReason
from brain.intelligence.feature_engine import FeatureEngine
from brain.intelligence.market_snapshot import MarketSnapshot, MarketSnapshotCollector
from brain.intelligence.mfe_mae import MFEMAETracker
from brain.intelligence.mistake_detector import MistakeDetectionEngine
from brain.intelligence.post_exit_tracker import PostExitTracker
from brain.intelligence.trade_autopsy import TradeAutopsyEngine
from brain.intelligence.trade_event_logger import TradeEventLogger
from brain.memory.database import DatabaseManager
from brain.memory.repository import BrainRepository


logger = logging.getLogger("trt_brain.bridge")


class V10BrainObserverBridge:
    """
    Read-only OBSERVER bridge for ProTraderV10Bot.
    All methods are exception-safe and non-blocking so live trading & SL/TP are never delayed.
    """

    def __init__(self, db_path: str = "database/tr_brain.db", config_path: Optional[str] = None):
        self.config = BrainConfig.from_yaml(config_path)
        self.enabled = self.config.enabled
        self.db = DatabaseManager(db_path)
        self.db.init_db()
        self.repo = BrainRepository(self.db)
        self.controller = AIBrainController(self.config)
        self.event_logger = TradeEventLogger(self.repo)
        self.controller.register_handler(self.event_logger.handle_event)
        self.controller.start()

        self.snapshot_collector = MarketSnapshotCollector(repo=self.repo)
        self.feature_engine = FeatureEngine()
        self.mfe_mae = MFEMAETracker(repo=self.repo)
        self.post_exit = PostExitTracker(
            repo=self.repo,
            window_minutes=self.config.intelligence.post_exit_minutes,
        )
        self.post_exit.recover_incomplete()
        self.autopsy = TradeAutopsyEngine()
        self.mistake_detector = MistakeDetectionEngine(repo=self.repo)

        self._active_trades: Dict[str, Dict[str, Any]] = {}  # symbol -> trade metadata
        self._snapshots: Dict[str, MarketSnapshot] = {}      # signal_id -> MarketSnapshot
        self._features: Dict[str, Dict[str, Optional[float]]] = {}  # signal_id -> features
        self._prev_open_symbols: Set[str] = set()

    def stop(self) -> None:
        self.controller.stop()

    def on_cycle_start(self, open_positions: List[Dict[str, Any]], client: Any, execution_mode: str = "TESTNET") -> None:
        if not self.enabled:
            return
        try:
            now_utc = datetime.now(timezone.utc)
            current_syms = {p["symbol"] for p in open_positions if float(p.get("positionAmt", 0)) != 0}

            # 1. Update MFE/MAE for active tracked positions
            for p in open_positions:
                sym = p.get("symbol", "")
                amt = float(p.get("positionAmt", 0))
                if amt == 0 or sym not in self._active_trades:
                    continue
                mark = float(p.get("markPrice", 0) or 0)
                if mark > 0:
                    trade_id = self._active_trades[sym]["trade_id"]
                    self.mfe_mae.update_price(trade_id, high_price=mark, low_price=mark, timestamp_utc=now_utc)

            # 2. Detect closed positions since previous cycle
            closed_syms = self._prev_open_symbols - current_syms
            for sym in closed_syms:
                if sym in self._active_trades:
                    self._finalize_closed_trade(sym, now_utc, execution_mode)

            # 3. Update active 180m post-exit watches
            watched_syms = {w.symbol for w in self.post_exit._watches.values() if not w.is_complete}
            for sym in watched_syms:
                try:
                    df_15m = client.fetch_klines(sym, "15m", limit=25, cache_ttl=20.0)
                    if df_15m is not None and not df_15m.empty:
                        last = df_15m.iloc[-1]
                        self.post_exit.update(
                            symbol=sym,
                            high_price=float(last["high"]),
                            low_price=float(last["low"]),
                            close_price=float(last["close"]),
                            now_utc=now_utc,
                        )
                except Exception:
                    pass

            self._prev_open_symbols = current_syms
        except Exception as exc:
            logger.warning("Observer on_cycle_start error: %s", exc)

    def on_signals_evaluated(
        self,
        all_candidates: List[Any],
        approved: List[Any],
        rejected: List[Dict[str, Any]],
        regime: Any,
        equity: float,
        open_count: int,
        client: Any,
        cfg: Dict[str, Any],
        execution_mode: str = "TESTNET",
    ) -> None:
        if not self.enabled:
            return
        try:
            now_utc = datetime.now(timezone.utc)
            approved_ids = {s.signal_id for s in approved}
            rej_map = {r["signal_id"]: r.get("reason", "REJECTED") for r in rejected if "signal_id" in r}

            for sig in all_candidates[:20]:
                is_acc = sig.signal_id in approved_ids
                rej_reason = None if is_acc else rej_map.get(sig.signal_id, "FILTERED")

                df_15m = client.fetch_klines(sig.symbol, "15m", limit=60, cache_ttl=30.0)
                df_1h = client.fetch_klines(sig.symbol, "1h", limit=60, cache_ttl=30.0)
                snap = self.snapshot_collector.capture(
                    signal_id=sig.signal_id,
                    symbol=sig.symbol,
                    module=sig.module,
                    direction=sig.direction,
                    entry_price=sig.entry_price,
                    sl_price=sig.sl_price,
                    tp1_price=sig.tp1_price,
                    tp2_price=sig.tp2_price,
                    quality_score=sig.quality_score,
                    accepted=is_acc,
                    rejection_reason=rej_reason,
                    strategy_version="V10",
                    strategy_params=cfg,
                    execution_mode=execution_mode,
                    df_15m=df_15m,
                    df_1h=df_1h,
                    btc_trend=getattr(regime, "btc_trend", None),
                    regime=getattr(regime, "regime", None),
                    open_positions_count=open_count,
                    account_equity=equity,
                    as_of_utc=now_utc,
                )
                fv = self.feature_engine.compute(snap, sig.entry_price, sig.sl_price, sig.tp1_price)
                self._snapshots[sig.signal_id] = snap
                self._features[sig.signal_id] = fv.features

                ev_type = BrainEventType.SIGNAL_ACCEPTED if is_acc else BrainEventType.SIGNAL_REJECTED
                self.controller.emit(BrainEvent(
                    event_type=ev_type,
                    symbol=sig.symbol,
                    signal_id=sig.signal_id,
                    direction=sig.direction,
                    price=sig.entry_price,
                    reason_code=rej_reason or "APPROVED",
                    execution_mode=execution_mode,
                    payload={"score": sig.quality_score, "engine": sig.engine},
                ))
        except Exception as exc:
            logger.warning("Observer on_signals_evaluated error: %s", exc)

    def on_trade_executed(
        self,
        sig: Any,
        equity: float,
        risk_pct: float,
        risk_usd: float,
        qty: float,
        cfg: Dict[str, Any],
        entry_res: Dict[str, Any],
        sl_res: Dict[str, Any],
        tp1_res: Dict[str, Any],
        tp2_res: Dict[str, Any],
        execution_mode: str = "TESTNET",
    ) -> None:
        if not self.enabled:
            return
        try:
            now_utc = datetime.now(timezone.utc)
            trade_id = f"TR-{sig.symbol}-{uuid.uuid4().hex[:8]}"
            actual_entry = float(entry_res.get("avgPrice") or 0) or float(sig.entry_price)
            cfg_hash = hashlib.sha256(json.dumps(cfg or {}, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]

            trade_data = {
                "trade_id": trade_id,
                "signal_id": sig.signal_id,
                "symbol": sig.symbol,
                "module": sig.module,
                "direction": sig.direction,
                "execution_mode": execution_mode,
                "strategy_version": "V10",
                "config_hash": cfg_hash,
                "status": "OPEN",
                "expected_entry_price": float(sig.entry_price),
                "actual_entry_price": actual_entry,
                "initial_sl_price": float(sig.sl_price),
                "current_sl_price": float(sig.sl_price),
                "tp1_price": float(sig.tp1_price),
                "tp2_price": float(sig.tp2_price),
                "initial_qty": float(qty),
                "remaining_qty": float(qty),
                "leverage": int(cfg.get("leverage", 5)),
                "risk_usd": float(risk_usd),
                "opened_at_utc": now_utc,
            }
            self.repo.save_trade(trade_data)
            self._active_trades[sig.symbol] = trade_data
            self._prev_open_symbols.add(sig.symbol)

            self.controller.emit(BrainEvent(
                event_type=BrainEventType.ENTRY_ORDER_FILLED,
                symbol=sig.symbol,
                trade_id=trade_id,
                signal_id=sig.signal_id,
                direction=sig.direction,
                quantity=float(qty),
                price=actual_entry,
                execution_mode=execution_mode,
                payload={"orderId": entry_res.get("orderId")},
            ))

            sl_ok = bool(sl_res.get("algoId") or sl_res.get("orderId"))
            self.controller.emit(BrainEvent(
                event_type=BrainEventType.SL_ORDER_CREATED if sl_ok else BrainEventType.SL_ORDER_FAILED,
                symbol=sig.symbol,
                trade_id=trade_id,
                signal_id=sig.signal_id,
                direction=sig.direction,
                price=float(sig.sl_price),
                execution_mode=execution_mode,
                payload={"sl_res": sl_res},
            ))

            snap = self._snapshots.get(sig.signal_id)
            self.mfe_mae.start_tracking(
                trade_id=trade_id,
                direction=sig.direction,
                entry_price=actual_entry,
                initial_sl_price=float(sig.sl_price),
                qty=float(qty),
                opened_at_utc=now_utc,
                atr_at_entry=snap.atr14 if snap else None,
            )
        except Exception as exc:
            logger.warning("Observer on_trade_executed error: %s", exc)

    def on_sl_modified(self, symbol: str, event_type: BrainEventType, old_sl: Optional[float], new_sl: float, profit_pct: float = 0.0) -> None:
        if not self.enabled:
            return
        try:
            t = self._active_trades.get(symbol, {})
            self.controller.emit(BrainEvent(
                event_type=event_type,
                symbol=symbol,
                trade_id=t.get("trade_id"),
                signal_id=t.get("signal_id"),
                previous_value=str(old_sl) if old_sl is not None else None,
                new_value=str(new_sl),
                payload={"profit_pct": round(profit_pct, 2)},
            ))
        except Exception:
            pass

    def _finalize_closed_trade(self, symbol: str, closed_at_utc: datetime, execution_mode: str) -> None:
        t = self._active_trades.pop(symbol, None)
        if not t:
            return
        trade_id = t["trade_id"]
        exc_state = self.mfe_mae.finalize_trade(trade_id)
        self.controller.emit(BrainEvent(
            event_type=BrainEventType.EXIT_COMPLETED,
            symbol=symbol,
            trade_id=trade_id,
            signal_id=t.get("signal_id"),
            direction=t.get("direction"),
            reason_code=ExitReason.UNKNOWN.value,
            execution_mode=execution_mode,
        ))
        self.post_exit.register_exit(
            trade_id=trade_id,
            symbol=symbol,
            direction=t["direction"],
            original_entry=t["actual_entry_price"],
            original_sl=t["initial_sl_price"],
            original_tp1=t.get("tp1_price"),
            original_tp2=t.get("tp2_price"),
            exit_time_utc=closed_at_utc,
        )
        t_closed = {**t, "closed_at_utc": closed_at_utc, "exit_reason": ExitReason.UNKNOWN.value}
        exc_dict = {"mfe_r": exc_state.mfe_r, "mae_r": exc_state.mae_r} if exc_state else None
        self.autopsy.analyze(t_closed, events=[], fills=[], excursion=exc_dict)
        self.mistake_detector.analyze(
            t_closed,
            events=[],
            fills=[],
            features=self._features.get(t.get("signal_id", "")),
            excursion=exc_dict,
        )

    def sync_binance_trades(self, user_trades: List[Dict[str, Any]], open_positions: List[Dict[str, Any]], execution_mode: str = "TESTNET") -> int:
        """
        Idempotently backfill recent Binance Futures userTrades & open positions into
        Brain DB so reports, autopsies, and mistake intelligence are immediately populated.
        """
        if not self.enabled:
            return 0
        synced = 0
        try:
            # 1. Track any currently open positions not yet in _active_trades
            for p in (open_positions or []):
                amt = float(p.get("positionAmt", 0) or 0)
                if amt == 0:
                    continue
                sym = p.get("symbol", "")
                if not sym or sym in self._active_trades:
                    continue
                side = "LONG" if amt > 0 else "SHORT"
                entry = float(p.get("entryPrice", 0) or 0)
                if entry <= 0:
                    continue
                now_utc = datetime.now(timezone.utc)
                sig_id = f"SYNC_OPEN_{sym}_{int(entry * 10000)}"
                tr_id = f"TR-SYNC-{sym}-{int(entry * 10000)}"
                sl_est = round(entry * (0.988 if side == "LONG" else 1.012), 6)

                self.repo.save_signal({
                    "signal_id": sig_id,
                    "symbol": sym,
                    "module": "V10_LIVE_SYNC",
                    "engine": "V10_LIVE_SYNC",
                    "direction": side,
                    "timeframe": "15m",
                    "entry_price": entry,
                    "sl_price": sl_est,
                    "quality_score": 80.0,
                    "accepted": True,
                    "strategy_version": "V10",
                    "config_hash": "sync",
                    "execution_mode": execution_mode,
                    "timestamp_utc": now_utc,
                })
                trade_data = {
                    "trade_id": tr_id,
                    "signal_id": sig_id,
                    "symbol": sym,
                    "module": "V10_LIVE_SYNC",
                    "direction": side,
                    "execution_mode": execution_mode,
                    "strategy_version": "V10",
                    "config_hash": "sync",
                    "status": "OPEN",
                    "expected_entry_price": entry,
                    "actual_entry_price": entry,
                    "initial_sl_price": sl_est,
                    "current_sl_price": sl_est,
                    "initial_qty": abs(amt),
                    "remaining_qty": abs(amt),
                    "leverage": int(p.get("leverage", 5) or 5),
                    "risk_usd": round(abs(amt) * abs(entry - sl_est), 2),
                    "opened_at_utc": now_utc,
                }
                if self.repo.save_trade(trade_data):
                    synced += 1
                self._active_trades[sym] = trade_data
                self._prev_open_symbols.add(sym)

            # 2. Backfill closed fills from Binance userTrades (last 7d)
            if isinstance(user_trades, list):
                entry_map: Dict[str, Dict[str, Any]] = {}
                for t in user_trades:
                    sym = t.get("symbol", "")
                    side = t.get("side", "")
                    qty = float(t.get("qty", 0) or 0)
                    price = float(t.get("price", 0) or 0)
                    rpnl = float(t.get("realizedPnl", 0) or 0)
                    fee = float(t.get("commission", 0) or 0)
                    ts_ms = int(t.get("time", 0) or 0)
                    tid = t.get("id")
                    if not sym or not tid:
                        continue
                    t_utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc) if ts_ms else datetime.now(timezone.utc)

                    if rpnl == 0:
                        entry_map[sym] = {"price": price, "qty": qty, "side": side, "fee": fee, "time": t_utc}
                        continue

                    ent = entry_map.get(sym, {})
                    ent_p = float(ent.get("price") or price)
                    ent_t = ent.get("time") or t_utc
                    ent_fee = float(ent.get("fee") or 0.0)
                    total_fee = fee + ent_fee
                    net_pnl = rpnl - total_fee
                    direction = "LONG" if side == "SELL" else "SHORT"
                    sl_est = round(ent_p * (0.988 if direction == "LONG" else 1.012), 6)
                    risk_usd = max(1.0, abs(ent_p - sl_est) * qty)
                    net_r = round(net_pnl / risk_usd, 3)

                    is_maker = bool(t.get("maker", False))
                    if rpnl < 0:
                        exit_reason = ExitReason.INITIAL_SL.value
                    elif is_maker:
                        exit_reason = ExitReason.TP1.value
                    else:
                        exit_reason = ExitReason.BREAKEVEN_SL.value if abs(net_pnl) < 1.0 else ExitReason.TP1.value

                    sig_id = f"BINANCE_HIST_{sym}_{tid}"
                    tr_id = f"TR-HIST-{sym}-{tid}"
                    self.repo.save_signal({
                        "signal_id": sig_id,
                        "symbol": sym,
                        "module": "BINANCE_HISTORY",
                        "engine": "V10",
                        "direction": direction,
                        "timeframe": "15m",
                        "entry_price": ent_p,
                        "sl_price": sl_est,
                        "accepted": True,
                        "strategy_version": "V10",
                        "config_hash": "hist",
                        "execution_mode": execution_mode,
                        "timestamp_utc": ent_t,
                    })
                    inserted = self.repo.save_trade({
                        "trade_id": tr_id,
                        "signal_id": sig_id,
                        "symbol": sym,
                        "module": "BINANCE_HISTORY",
                        "direction": direction,
                        "execution_mode": execution_mode,
                        "strategy_version": "V10",
                        "config_hash": "hist",
                        "status": "CLOSED",
                        "expected_entry_price": ent_p,
                        "actual_entry_price": ent_p,
                        "initial_sl_price": sl_est,
                        "current_sl_price": sl_est,
                        "initial_qty": qty,
                        "remaining_qty": 0.0,
                        "leverage": 5,
                        "risk_usd": round(risk_usd, 2),
                        "avg_exit_price": price,
                        "exit_reason": exit_reason,
                        "gross_pnl": round(rpnl, 4),
                        "total_fees": round(total_fee, 4),
                        "funding_pnl": 0.0,
                        "net_pnl": round(net_pnl, 4),
                        "net_result_r": net_r,
                        "opened_at_utc": ent_t,
                        "closed_at_utc": t_utc,
                    })
                    if inserted:
                        synced += 1
                        self.mistake_detector.analyze(
                            {
                                "trade_id": tr_id,
                                "direction": direction,
                                "expected_entry_price": ent_p,
                                "actual_entry_price": ent_p,
                                "exit_reason": exit_reason,
                                "net_pnl": net_pnl,
                            },
                            events=[],
                            fills=[{"fill_role": "TP1"}] if exit_reason == ExitReason.TP1.value else [],
                        )
        except Exception as exc:
            logger.warning("Observer sync_binance_trades error: %s", exc)
        return synced
