# Identified Bugs, Gaps & Calculation Inconsistencies (Step 01 Audit)

> **Note:** Documented for awareness and AI Brain Mistake Detection rules. **No source code was modified in Step 01.**

---

## 1. Critical / High-Severity Findings

### BUG-01: `PortfolioRiskManager.record_trade_outcome()` Is Never Called (`v10_risk.py:155`)
- **Evidence:** `record_trade_outcome(net_pnl)` is defined in `v10_risk.py` L155, but `Select-String` across all `.py` files confirms **zero call sites**.
- **Impact:** `consecutive_losses` in `v10_risk_state.json` never increments on closed losing trades, so the **3-consecutive-loss circuit breaker (`CONSECUTIVE_LOSS_LIMIT_3`) is inactive** in V10.

### BUG-02: `SignalFusionCoordinator.seen_signal_ids` Is In-Memory Only (`v10_risk.py:27`)
- **Evidence:** `self.seen_signal_ids: set = set()` resets on every process restart/redeploy.
- **Impact:** If the bot restarts while the latest completed 15m/1h/4h candle still satisfies entry criteria, the exact same `signal_id` can be re-evaluated and re-entered if the previous position closed.

### BUG-03: SL/TP Placed From Signal Candle Close, Not Actual Market Fill (`pro_trader_v10.py:84-101`)
- **Evidence:** `execute_trade()` calls `place_market_order()` and then places `SL`, `TP1`, and `TP2` using `sig.sl_price`, `sig.tp1_price`, `sig.tp2_price` (derived from `sig.entry_price` = last completed candle close).
- **Impact:** Slippage between candle close and actual fill price distorts the real R-multiple and can place SL closer than intended (or trigger immediate rejection if market already crossed SL).

### BUG-04: Silent SL Replacement Failure in `manage_active_positions()` (`pro_trader_v10.py:194-198`)
- **Evidence:** Existing SL algo order is cancelled (`cancel_algo_order`) *before* `place_stop_loss_algo()` is called, and the return value of `place_stop_loss_algo()` is not checked for `algoId` or error.
- **Impact:** If the new SL order is rejected (e.g., `-2021 Order would immediately trigger`), the position remains **unprotected without an SL** until the next 1-minute cycle.

### BUG-05: `get_open_algo_orders()` Error Ambiguity (`pro_trader_v10.py:134, 158`)
- **Evidence:** On API error/timeout, `get_open_algo_orders()` returns `[]`. `manage_active_positions()` treats `[]` as "missing SL" and places a `1.2%` emergency SL.
- **Impact:** Transient API failures can create **duplicate SL orders** on Binance.

---

## 2. Medium-Severity / Architectural Gaps

### GAP-01: Engine 3 `tp3_price` Dropped During Signal Conversion (`v10_engine3_swing.py:333-362`)
- `SwingTrendEngine.calculate_levels()` computes `tp1 (1.5R)`, `tp2 (3.0R)`, `tp3 (5.0R)`, but `to_candidate_signal()` maps only `tp1_price` and `tp2_price` into `CandidateSignal`, and `execute_trade()` hardcodes `50% TP1 / 30% TP2 / 20% Runner`.

### GAP-02: No Persistent Trade / Lifecycle Event Memory
- `v10_audit_log.json` is capped at 400 entries and does not record `EXIT_COMPLETED`, MFE/MAE, actual fill slippage, or post-exit price recovery.

### GAP-03: No Explicit Exit Reason Attribution
- `web_server.py` infers trade outcomes (`TP1`, `SL`, `BREAKEVEN`) heuristically from `realizedPnl` and `movePct` instead of explicit lifecycle event codes.

### GAP-04: Early Breakeven (`+0.80%` -> `+0.15%`) Often Fires Before `TP1` (`1.8R`)
- When SL distance is `1.2%–2.0%`, `TP1` (`1.8R`) requires `+2.16%–3.60%`, but BE activates at `+0.80%`, frequently stopping out winning setups on normal noise before `TP1`.
