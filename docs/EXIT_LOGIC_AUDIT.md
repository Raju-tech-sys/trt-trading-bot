# Exit Logic & Unexpected Position Close Audit (Step 01)

## 1. Every Function Capable of Closing or Modifying a Position

| File & Function | Trigger / Mechanism | Order Type |
|---|---|---|
| `pro_trader_v10.py` → `execute_trade()` (L91-101) | Places initial protective SL (`100%` qty) and two take-profit limit orders: `TP1` (`50%` qty @ `1.8R`) and `TP2` (`30%` qty @ `3.5R`). Remaining `20%` is an unmanaged runner trailed by SL. | `STOP_MARKET` (Algo `MARK_PRICE`, `reduceOnly=true`) + `LIMIT` (`reduceOnly=true`) |
| `pro_trader_v10.py` → `manage_active_positions()` (L124-198) | Runs every 1 minute:<br>1. If no `STOP_MARKET` algo order found -> places `1.2%` emergency SL.<br>2. If `profit_pct >= 0.80%` and `< 1.50%` -> cancels old SL and places Breakeven SL at `entry * 1.0015` (LONG) or `entry * 0.9985` (SHORT).<br>3. If `profit_pct >= 1.50%` -> cancels old SL and trails SL using `15m` 6-bar swing low/high (`* 0.998` / `* 1.002`), floored at `entry ± 0.30%`. | `DELETE /fapi/v1/algoOrder` + `POST /fapi/v1/algoOrder` |
| `web_server.py` → `_cmd_close()` (L355-417) | Manual chat command (`close SYMBOL` or `close all`): cancels all open orders & algo orders for symbol, then places `MARKET` `reduceOnly=true` close. | `MARKET` (`reduceOnly=true`) |
| `web_server.py` → `_cmd_modify_sl()` (L421-500) | Manual chat command (`sl SYMBOL PRICE`): cancels existing SL orders and places new `STOP_MARKET` algo order. | `STOP_MARKET` (Algo `MARK_PRICE`) |
| Exchange-side | Liquidation or manual action directly on Binance UI. | Exchange Liquidation / Manual |

*(Note: `backtest_engine.py` simulates exits in `Position`/bar loop for historical backtests only and has no live exchange access.)*

---

## 2. Why Positions May Close Before Reaching TP1/TP2 or Expected SL

1. **Premature Early Breakeven (`0.80%` profit -> `+0.15%` SL):**
   - `manage_active_positions()` shifts the entire SL to `entry + 0.15%` as soon as unrealized profit hits `+0.80%` (even before TP1 at `1.8R`, which for a `1.2%–2.0%` SL is `+2.16%–3.60%`!).
   - A normal `+0.80% -> +0.15%` (`0.65%`) pullback immediately stops out the entire position at `+0.15%` (which after `~0.08%–0.10%` roundtrip taker fees is near zero or slight loss).

2. **Signal-Price vs Actual-Fill Mismatch (`execute_trade()` L77-101):**
   - `sl_price`, `tp1_price`, and `tp2_price` are computed from `sig.entry_price` (the **last completed candle close**), NOT from the actual `MARKET` order fill price (`avgPrice`).
   - If price moved against the trade between candle close and market fill, the actual SL distance is narrower than `sig.sl_dist_pct`, causing earlier-than-expected SL hits.

3. **Cancel-Then-Replace SL Race / Silent Failure (`manage_active_positions()` L194-198):**
   - The bot cancels `existing_sl` **before** placing the new SL and **does not check** whether `place_stop_loss_algo()` succeeded.
   - If the new SL fails (e.g. Binance `-2021 Order would immediately trigger` because mark price ticked past `target_sl`), the position is left **naked (no SL)** for up to 60 seconds, after which the reconciler places a `1.2%` emergency SL (possibly wider or narrower than intended).

4. **Missing Algo-Order Response Validation (`manage_active_positions()` L134-163):**
   - `get_open_algo_orders()` returns `[]` on API error/timeout. The reconciler cannot distinguish "no SL exists" from "API call failed", so it can place **duplicate SL orders** at `1.2%`.

5. **Orphaned TP1/TP2 Limit Orders:**
   - When SL triggers on the exchange, `LIMIT` TP1/TP2 orders (`reduceOnly=true`) are not automatically cancelled by `pro_trader_v10.py` unless a new trade or manual close runs.

6. **No Explicit Exit-Reason Tracking:**
   - Live exits are never recorded with an explicit exit reason (`INITIAL_SL`, `BREAKEVEN_SL`, `TP1`, `TP2`, `MANUAL_EXIT`, `UNKNOWN`). `web_server.py` infers `BREAKEVEN` / `SL` / `TP` heuristically from `realizedPnl` and `movePct`.
