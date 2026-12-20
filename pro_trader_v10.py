"""
T.R Technology — Pro Trader V10 Orchestrator
Integrates:
- Market Data & Institutional Intelligence (v10_data)
- Shared Market Regime Detection (v10_regime)
- Engine 1 (SMC Pullback) & Engine 2 (Institutional Breakout) (v10_engines)
- Signal Fusion & Portfolio Risk Management (v10_risk)
- Audit Logging, Idempotent Execution, Early Breakeven, & 3-Tier Exits (v10_analytics)
"""
import gc
import json
import os
import time
from datetime import datetime, timezone
from typing import Dict, List
import numpy as np

from v10_data import BinanceV10Client
from v10_regime import MarketRegimeDetector, RegimeAssessment
from v10_engines import SMCPullbackEngine, InstitutionalBreakoutEngine, CandidateSignal
from v10_risk import SignalFusionCoordinator, PortfolioRiskManager
from v10_analytics import AuditLogger
from v10_prebreakout import PreBreakoutDetector
from v10_engine3_swing import SwingTrendEngine
from brain.events import BrainEventType
from brain.observer_bridge import V10BrainObserverBridge


class ProTraderV10Bot:
    """Institutional Multi-Engine Trading Bot (V10)."""

    def __init__(self, client: BinanceV10Client, max_open_positions: int = 5, enable_brain: bool = True):
        self.client = client
        self.regime_detector = MarketRegimeDetector()
        self.engine1 = SMCPullbackEngine(client)
        self.engine2 = InstitutionalBreakoutEngine(client, min_volume_usd=10_000_000)
        self.engine3 = SwingTrendEngine(client)
        self.prebreakout = PreBreakoutDetector(client)
        self.fusion = SignalFusionCoordinator(min_trade_score=75)
        self.risk_mgr = PortfolioRiskManager(max_open_positions=max_open_positions)
        self.audit = AuditLogger()
        self.dir_path = os.path.dirname(os.path.abspath(__file__))
        self.brain = V10BrainObserverBridge() if enable_brain else None

    def _load_runtime_config(self) -> Dict:
        defaults = {"risk_pct": 0.75, "leverage": 5, "margin_type": "CROSSED", "kill_switch": False}
        cfg_file = os.path.join(self.dir_path, "bot_config.json")
        try:
            if os.path.exists(cfg_file):
                with open(cfg_file, "r", encoding="utf-8") as f:
                    return {**defaults, **json.load(f)}
        except Exception:
            pass
        return defaults

    def execute_trade(self, sig: CandidateSignal, equity: float, risk_pct: float, cfg: Dict):
        qty_prec, price_prec = self.client.get_symbol_precision(sig.symbol)
        min_qty, min_notional = self.client.get_symbol_limits(sig.symbol)

        qty, risk_usd = self.risk_mgr.calculate_position_qty(
            equity_usdt=equity,
            risk_pct=risk_pct,
            entry_price=sig.entry_price,
            sl_price=sig.sl_price,
            qty_prec=qty_prec,
            min_qty=min_qty,
            min_notional=min_notional,
        )
        if qty <= 0:
            self.audit.log_event("EXECUTION_SKIPPED_QTY", {"symbol": sig.symbol, "score": sig.quality_score})
            return

        order_side = "BUY" if sig.direction == "LONG" else "SELL"
        close_side = "SELL" if sig.direction == "LONG" else "BUY"
        lev = int(cfg.get("leverage", 5))
        margin_type = cfg.get("margin_type", "CROSSED")

        print(f"\n{'='*72}")
        print(f"[V10 EXECUTE] {sig.symbol} {sig.direction} | {sig.module} | Score: {sig.quality_score}/100 ({sig.quality_grade})")
        print(f"   Entry ~${sig.entry_price} | SL ${sig.sl_price} ({sig.sl_dist_pct}%) | TP1 ${sig.tp1_price} | TP2 ${sig.tp2_price}")
        print(f"   Equity ${equity:.2f} | Risk {risk_pct}% (${risk_usd}) | Qty {qty} | Lev {lev}x {margin_type}")

        try:
            self.client.set_margin_type(sig.symbol, margin_type)
            self.client.set_leverage(sig.symbol, lev)

            entry_res = self.client.place_market_order(sig.symbol, order_side, qty)
            if "orderId" not in entry_res:
                self.audit.log_event("ENTRY_FAILED", {"symbol": sig.symbol, "response": entry_res})
                print(f"   [V10 ERROR] Entry failed: {entry_res}")
                return

            # Mandatory protective stop immediately after entry
            sl_res = self.client.place_stop_loss_algo(sig.symbol, close_side, qty, sig.sl_price)

            # 3-Tier Exit Allocation: 50% TP1 (1.8R), 30% TP2 (3.5R), 20% Runner (15M trailed)
            tp1_qty = round(qty * 0.50, qty_prec)
            tp2_qty = round(qty * 0.30, qty_prec)
            tp1_res = {}
            tp2_res = {}
            if tp1_qty >= min_qty and (tp1_qty * sig.tp1_price) >= min_notional:
                tp1_res = self.client.place_take_profit_limit(sig.symbol, close_side, tp1_qty, sig.tp1_price, tag="tp1")
            if tp2_qty >= min_qty and (tp2_qty * sig.tp2_price) >= min_notional:
                tp2_res = self.client.place_take_profit_limit(sig.symbol, close_side, tp2_qty, sig.tp2_price, tag="tp2")

            self.fusion.mark_executed(sig.signal_id)
            if self.brain:
                self.brain.on_trade_executed(
                    sig=sig,
                    equity=equity,
                    risk_pct=risk_pct,
                    risk_usd=risk_usd,
                    qty=qty,
                    cfg=cfg,
                    entry_res=entry_res,
                    sl_res=sl_res,
                    tp1_res=tp1_res,
                    tp2_res=tp2_res,
                    execution_mode="TESTNET" if self.client.testnet else "LIVE",
                )
            self.audit.log_event("TRADE_EXECUTED", {
                "signal_id": sig.signal_id,
                "symbol": sig.symbol,
                "direction": sig.direction,
                "engine": sig.engine,
                "score": sig.quality_score,
                "score_components": sig.score_components,
                "risk_pct": risk_pct,
                "risk_usd": risk_usd,
                "qty": qty,
                "entry_order_id": entry_res.get("orderId"),
                "sl_algo_id": sl_res.get("algoId") or sl_res.get("orderId"),
                "tp1_order_id": tp1_res.get("orderId"),
                "tp2_order_id": tp2_res.get("orderId"),
            })
            print(f"   [V10 OK] Entry={entry_res.get('orderId')} | SL={sl_res.get('algoId')} | TP1={tp1_res.get('orderId')} | TP2={tp2_res.get('orderId')}")
        except Exception as e:
            self.audit.log_event("EXECUTION_EXCEPTION", {"symbol": sig.symbol, "error": str(e)})
            print(f"   [V10 EXECUTION ERROR] {sig.symbol}: {e}")

    def manage_active_positions(self, open_positions: List[dict]):
        """
        V10 Position Protection & Trailing:
        1. Verify exchange-side SL exists; if missing, place protective SL immediately.
        2. At >= +0.80% profit: shift SL to fee-covered Breakeven (+0.15%).
        3. At >= +1.50% profit: trail SL using confirmed 15M swing structure (never widen risk).
        """
        if not open_positions:
            return

        algo_orders = self.client.get_open_algo_orders()
        for p in open_positions:
            try:
                sym = p["symbol"]
                amt = float(p.get("positionAmt", 0))
                if amt == 0:
                    continue
                side = "LONG" if amt > 0 else "SHORT"
                close_side = "SELL" if side == "LONG" else "BUY"
                entry = float(p.get("entryPrice", 0))
                mark = float(p.get("markPrice", 0))
                if entry <= 0 or mark <= 0:
                    continue

                _, price_prec = self.client.get_symbol_precision(sym)
                existing_sl = None
                for ao in algo_orders:
                    if ao.get("symbol") == sym and ao.get("orderType") in ["STOP_MARKET", "STOP", "STOP_LOSS"]:
                        existing_sl = ao
                        break

                current_sl = float(existing_sl.get("triggerPrice", 0)) if existing_sl else None

                # Reconciliation: restore protective SL if missing
                if current_sl is None or current_sl <= 0:
                    emergency_sl = round(entry * (0.988 if side == "LONG" else 1.012), price_prec)
                    self.client.place_stop_loss_algo(sym, close_side, abs(amt), emergency_sl)
                    self.audit.log_event("SL_RESTORED", {"symbol": sym, "sl": emergency_sl})
                    if self.brain:
                        self.brain.on_sl_modified(sym, BrainEventType.SL_ORDER_CREATED, None, emergency_sl, 0.0)
                    print(f"   [V10 RECONCILE] Restored missing SL for {sym} at ${emergency_sl}")
                    continue

                profit_pct = ((mark - entry) / entry * 100.0) if side == "LONG" else ((entry - mark) / entry * 100.0)
                if profit_pct < 0.80:
                    continue

                target_sl = None
                if profit_pct < 1.50:
                    # Early Breakeven (+0.15% buffer to cover taker fees)
                    be_sl = round(entry * (1.0015 if side == "LONG" else 0.9985), price_prec)
                    if side == "LONG" and current_sl < entry and be_sl < mark * 0.996:
                        target_sl = be_sl
                    elif side == "SHORT" and current_sl > entry and be_sl > mark * 1.004:
                        target_sl = be_sl
                else:
                    # Trail using confirmed 15M swing structure
                    df_15m = self.client.fetch_klines(sym, "15m", limit=24, cache_ttl=15.0)
                    if not df_15m.empty:
                        if side == "LONG":
                            cand = round(float(df_15m["low"].iloc[-6:].min()) * 0.998, price_prec)
                            min_p = round(entry * 1.003, price_prec)
                            cand_sl = max(cand, min_p)
                            if cand_sl > entry and cand_sl < mark * 0.996 and cand_sl > current_sl * 1.002:
                                target_sl = cand_sl
                        else:
                            cand = round(float(df_15m["high"].iloc[-6:].max()) * 1.002, price_prec)
                            min_p = round(entry * 0.997, price_prec)
                            cand_sl = min(cand, min_p)
                            if cand_sl < entry and cand_sl > mark * 1.004 and cand_sl < current_sl * 0.998:
                                target_sl = cand_sl

                if target_sl is not None:
                    if existing_sl and existing_sl.get("algoId"):
                        self.client.cancel_algo_order(existing_sl["algoId"])
                    self.client.place_stop_loss_algo(sym, close_side, abs(amt), target_sl)
                    if self.brain:
                        ev_t = BrainEventType.BREAKEVEN_ACTIVATED if profit_pct < 1.50 else BrainEventType.STOP_LOSS_MODIFIED
                        self.brain.on_sl_modified(sym, ev_t, current_sl, target_sl, profit_pct)
                    print(f"   [V10 SL SHIFT] {sym} {side}: ${current_sl} -> ${target_sl} (Profit {profit_pct:+.2f}%)")
            except Exception as e:
                print(f"   [V10 SL MANAGE ERROR] {p.get('symbol')}: {e}")

    def _export_live_status(
        self,
        equity: float,
        open_positions: List[dict],
        scan_res: Dict,
        regime: RegimeAssessment,
        approved: List[CandidateSignal],
        rejected: List[Dict],
        pre_breakout: Dict = None,
    ):
        try:
            screened = {}
            for g in scan_res["overview"].get("gainers", [])[:5]:
                screened[g["symbol"]] = {"vol": f"${g['volume_usd']/1e6:.1f}M", "structure": "TOP GAINER", "status": f"{g['change']:+}% (24h)"}
            for l in scan_res["overview"].get("losers", [])[:5]:
                screened[l["symbol"]] = {"vol": f"${l['volume_usd']/1e6:.1f}M", "structure": "TOP LOSER", "status": f"{l['change']:+}% (24h)"}
            for s in scan_res.get("squeezes", [])[:5]:
                screened[s["symbol"]] = {"vol": f"VolSurge {s['vol_surge']}x", "structure": f"SQUEEZE {s['box_pct']}%", "status": f"1H: {s['htf_bias']}"}

            now_ts = time.time()
            now_utc = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
            actionable = []
            for sig in approved[:6]:
                actionable.append({
                    "symbol": sig.symbol,
                    "direction": sig.direction,
                    "module": sig.module,
                    "quality_score": sig.quality_score,
                    "quality_grade": sig.quality_grade,
                    "suggested_risk_pct": 0.75 if sig.quality_score >= 85 else (0.50 if sig.quality_score >= 75 else 0.0),
                    "score_components": sig.score_components,
                    "trigger_type": sig.trigger_type,
                    "current_price": sig.current_price,
                    "entry_price": sig.entry_price,
                    "sl_price": sig.sl_price,
                    "sl_dist_pct": sig.sl_dist_pct,
                    "tp1_price": sig.tp1_price,
                    "tp2_price": sig.tp2_price,
                    "target_move_pct": sig.target_move_pct,
                    "rr_ratio": sig.rr_ratio,
                    "vol_surge": sig.vol_surge,
                    "box_pct": sig.box_pct,
                    "disp_pct": sig.disp_pct,
                    "htf_bias": sig.htf_bias,
                    "reason": sig.reason,
                    "status": "ACTIVE",
                    "status_reason": getattr(sig, "manual_reason", None) or ("V10 Score Approved — Manual Entry Ready" if sig.quality_score >= 75 else "Watch Only (<75)"),
                    "is_invalid": False,
                    "action_mode": "MANUAL_READY",
                    "detected_timestamp": sig.detected_timestamp or now_ts,
                    "detected_at": now_utc,
                })

            payload = {
                "version": "V10",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "balance": round(equity, 2),
                "open_count": len(open_positions),
                "total_eligible_universe": scan_res["overview"].get("total_eligible", 0),
                "deep_scanned": scan_res.get("scanned_count", 0),
                "active_breakouts": len(actionable),
                "actionable_breakouts": actionable,
                "gainers": scan_res["overview"].get("gainers", [])[:8],
                "losers": scan_res["overview"].get("losers", [])[:8],
                "squeezes": scan_res.get("squeezes", [])[:8],
                "screened_tokens": screened,
                "regime": regime.to_dict(),
                "risk_state": {
                    "max_positions": self.risk_mgr.max_open_positions,
                    "consecutive_losses": self.risk_mgr.state.get("consecutive_losses", 0),
                    "paused_reason": self.risk_mgr.state.get("paused_reason"),
                    "day_start_equity": round(self.risk_mgr.state.get("day_start_equity", equity), 2),
                },
                "rejected_signals_count": len(rejected),
                "pre_breakout": pre_breakout or {},
            }

            def _json_safe(o):
                if isinstance(o, (np.bool_, bool)):
                    return bool(o)
                if isinstance(o, (np.floating, float)):
                    return float(o)
                if isinstance(o, (np.integer, int)):
                    return int(o)
                return str(o)

            status_file = os.path.join(self.dir_path, "live_status.json")
            tmp_file = status_file + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, default=_json_safe)
            os.replace(tmp_file, status_file)
        except Exception as e:
            print(f"[V10 STATUS EXPORT ERROR]: {e}")

    def run_cycle(self):
        cfg = self._load_runtime_config()
        equity = self.client.get_usdt_wallet_balance()
        open_pos = self.client.get_open_positions()
        open_symbols = {p["symbol"] for p in open_pos}

        if self.brain:
            self.brain.on_cycle_start(open_pos, self.client, execution_mode="TESTNET" if self.client.testnet else "LIVE")

        # 0. Active position reconciliation & trailing
        if open_pos:
            self.manage_active_positions(open_pos)

        # 1. Shared Market Regime Detection
        btc_1h = self.client.fetch_klines("BTCUSDT", "1h", limit=80, cache_ttl=30.0)
        regime = self.regime_detector.assess(btc_1h)
        print(f"\n[PRO TRADER V10] {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')} | Equity: ${equity:.2f} | Open: {len(open_pos)}/{self.risk_mgr.max_open_positions} | Regime: {regime.regime} (BTC {regime.btc_trend}, ADX {regime.adx_14})")

        # 2. Universe Scan (Engine 2) + Equal-Merit SMC Scan (Engine 1) + Multi-TF Swing Trend (Engine 3)
        scan_res = self.engine2.scan_universe(regime, max_candidates=35)
        all_candidates: List[CandidateSignal] = []
        if regime.allow_engine2:
            all_candidates.extend(scan_res.get("candidates", []))
        if regime.allow_engine1:
            smc_pool = scan_res.get("pool_symbols", [])[:15] or self.engine1.watchlist
            for sym in smc_pool:
                sig1 = self.engine1.evaluate(sym, regime)
                if sig1:
                    all_candidates.append(sig1)

        if regime.risk_multiplier > 0:
            swing_pool = scan_res.get("pool_symbols", [])[:20] or self.engine1.watchlist
            for sym in swing_pool:
                sig3 = self.engine3.evaluate(sym, regime_bias=regime.btc_trend)
                if sig3:
                    all_candidates.append(self.engine3.to_candidate_signal(sig3))

        # 3. Signal Fusion (Deduplicate, resolve conflicts, filter < 75)
        approved, rejected = self.fusion.fuse(all_candidates, open_symbols)
        if rejected:
            self.audit.log_event("SIGNALS_REJECTED", {"count": len(rejected), "items": rejected[:10]})

        if self.brain and all_candidates:
            self.brain.on_signals_evaluated(
                all_candidates=all_candidates,
                approved=approved,
                rejected=rejected,
                regime=regime,
                equity=equity,
                open_count=len(open_pos),
                client=self.client,
                cfg=cfg,
                execution_mode="TESTNET" if self.client.testnet else "LIVE",
            )

        # 4. Portfolio Risk Approval & Execution (Auto-trade perfect setups)
        executed_symbols = set()
        blocked_reasons = {}
        if not cfg.get("kill_switch", False):
            for sig in approved:
                allowed, reason, risk_pct = self.risk_mgr.can_open_trade(sig, open_pos, equity, regime)
                if allowed:
                    self.execute_trade(sig, equity, risk_pct, cfg)
                    executed_symbols.add(sig.symbol)
                    open_pos = self.client.get_open_positions()
                else:
                    blocked_reasons[sig.symbol] = reason
                    self.audit.log_event("RISK_GATE_BLOCKED", {"symbol": sig.symbol, "score": sig.quality_score, "reason": reason})
        else:
            print("   [V10 KILL SWITCH ACTIVE] New entries halted.")

        # Remaining non-executed A+/A setups + top Watch-Only / 4H Squeeze plans go to Manual Trade Radar
        manual_radar: List[CandidateSignal] = []
        for s in approved:
            if s.symbol not in executed_symbols and s.symbol not in open_symbols:
                risk_lbl = "0.75% Risk (A+)" if s.quality_score >= 85 else "0.50% Risk (A)"
                why = blocked_reasons.get(s.symbol, "Manual Entry Ready")
                s.manual_reason = f"{why} · Suggested {risk_lbl}"
                manual_radar.append(s)

        if len(manual_radar) < 6:
            seen_manual = {s.symbol for s in manual_radar} | executed_symbols | open_symbols
            runners = sorted([c for c in all_candidates if c.symbol not in seen_manual], key=lambda x: x.quality_score, reverse=True)
            for r_sig in runners:
                manual_radar.append(r_sig)
                seen_manual.add(r_sig.symbol)
                if len(manual_radar) >= 6:
                    break

        # Also add top 4H Squeeze breakout plans if radar still has < 6 items
        if len(manual_radar) < 6:
            seen_manual = {s.symbol for s in manual_radar} | executed_symbols | open_symbols
            for sq in scan_res.get("squeezes", []):
                sym = sq["symbol"]
                if sym in seen_manual or sq.get("htf_bias") == "NEUTRAL":
                    continue
                _, price_prec = self.client.get_symbol_precision(sym)
                is_long = sq["htf_bias"] == "BULLISH"
                entry_p = round(sq["box_high"] * 1.001 if is_long else sq["box_low"] * 0.999, price_prec)
                sl_p = round(entry_p * (0.988 if is_long else 1.012), price_prec)
                sl_d = abs(entry_p - sl_p)
                tp1_p = round(entry_p + (1.8 * sl_d) if is_long else entry_p - (1.8 * sl_d), price_prec)
                tp2_p = round(entry_p + (3.5 * sl_d) if is_long else entry_p - (3.5 * sl_d), price_prec)
                sq_score = min(84, max(75, int(86 - sq["box_pct"] * 2)))
                sq_sig = CandidateSignal(
                    signal_id=f"{sym}_{'LONG' if is_long else 'SHORT'}_SQ_PLAN",
                    symbol=sym,
                    direction="LONG" if is_long else "SHORT",
                    engine="ENGINE_2_BREAKOUT",
                    module="4H SQUEEZE BREAKOUT PLAN",
                    entry_price=entry_p,
                    current_price=round(sq["price"], price_prec),
                    sl_price=sl_p,
                    tp1_price=tp1_p,
                    tp2_price=tp2_p,
                    target_move_pct=round(abs(tp2_p - entry_p) / entry_p * 100.0, 2),
                    sl_dist_pct=1.2,
                    rr_ratio=3.5,
                    quality_score=sq_score,
                    quality_grade="A High Probability",
                    trigger_type="BREAKOUT_PLAN",
                    vol_surge=sq["vol_surge"],
                    box_pct=sq["box_pct"],
                    disp_pct=sq["disp_pct"],
                    htf_bias=sq["htf_bias"],
                    reason=f"4H Squeeze ({sq['box_pct']}%) Plan: 1H {sq['htf_bias']}. {'Buy-stop' if is_long else 'Sell-stop'} @ ${entry_p}",
                    detected_timestamp=time.time(),
                )
                sq_sig.manual_reason = "4H Squeeze Trigger Plan · Suggested 0.50% Risk (A)"
                manual_radar.append(sq_sig)
                seen_manual.add(sym)
                if len(manual_radar) >= 6:
                    break

        # 5. Pre-Breakout & Early Accumulation Scan (Discovery Only — Spot + Futures)
        prebo_res = self.prebreakout.scan(regime, btc_1h)

        # Observe squeeze/radar watch setups when no main engine triggered
        if self.brain and not all_candidates and manual_radar:
            self.brain.on_signals_evaluated(
                all_candidates=manual_radar,
                approved=[],
                rejected=[{"signal_id": s.signal_id, "reason": "RADAR_WATCH_ONLY"} for s in manual_radar],
                regime=regime,
                equity=equity,
                open_count=len(open_pos),
                client=self.client,
                cfg=cfg,
                execution_mode="TESTNET" if self.client.testnet else "LIVE",
            )

        # 6. Export live_status.json & free memory
        self._export_live_status(equity, open_pos, scan_res, regime, manual_radar, rejected, pre_breakout=prebo_res)
        gc.collect()

    def start(self):
        print("=" * 78)
        print("  T.R TECHNOLOGY PRO TRADER V10 — INSTITUTIONAL MULTI-ENGINE SYSTEM")
        print("  - Engine 1: SMC Pullback Reversal (1H + 15M Sweep/BOS/FVG + 5M)")
        print("  - Engine 2: Institutional Universe Breakout (4H Squeeze + 1H Retest)")
        print("  - Engine 3: Swing Trend Follower (1W + 1D + 4H Fib + 1H Pullback/MACD)")
        print("  - Shared Regime, 0-100 Scorecard, Portfolio Risk & 3-Tier Exits")
        print("=" * 78)

        self.run_cycle()
        last_min = -1
        while True:
            try:
                now = datetime.now(timezone.utc)
                if now.minute != last_min:
                    time.sleep(2)
                    self.run_cycle()
                    last_min = now.minute
                time.sleep(1)
            except Exception as e:
                print(f"[V10 LOOP ERROR]: {e}")
                time.sleep(5)
