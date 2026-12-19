# T.R Technology Trading Bot — Architecture Audit (Step 01)

> **Audit Scope:** Read-only code audit of `trt_trading_bot` (`Pro Trader V10` live system + legacy/backtest modules). Zero source code or strategy parameters modified.

---

## 1. Programming Language & Stack
- **Language:** Python 3.11 (`.venv`)
- **Core Libraries:** `requests`, `pandas`, `numpy`, `pyarrow`/parquet (data cache)
- **Web & UI:** Python `http.server.ThreadingHTTPServer` (`web_server.py`) serving a single-file Tailwind/Canvas SPA (`trt_bot_app.html`)
- **Deployment:** Render.com (`render_start.py` spawns `ProTraderBotThread` daemon + `web_server.run_server()` on main thread)
- **Exchange:** Binance USDT-M Futures (`testnet.binancefuture.com` when `BINANCE_TESTNET=true`, `fapi.binance.com` for public market radar/klines)

---

## 2. Entry Points
| Entry Point | Role |
|---|---|
| `render_start.py` | Cloud/production runner: starts `ProTraderV10Bot` in `ProTraderBotThread` (auto-restarts on exception every 5s) and runs `web_server.run_server()` on `PORT` (default `8080`). |
| `pro_trader_v10.py` | Active V10 live trading orchestrator (`ProTraderV10Bot.start()` -> `run_cycle()` every UTC minute). |
| `web_server.py` | HTTP API & dashboard server (`/api/live`, `/api/report`, `/api/negative-funding`, `/api/funding-history`, `/api/chat`, `/api/debug`) + starts `NegativeFundingRadar` daemon. |
| `main.py` / `backtest_engine.py` | Legacy Phase-1 backtest runner (`ModuleA`, `ModuleB`, `BacktestEngine` on `SOLUSDT`/`INJUSDT` 15m/1h/4h). |

---

## 3. Active V10 Strategy & Risk Modules
| Module | Responsibility |
|---|---|
| `v10_data.py` | `BinanceV10Client` (signed REST, retries, `exchangeInfo` precision/limits cache, completed-candle `fetch_klines` excluding active unclosed candle) + `compute_v10_indicators()` (EMA20, EMA50, RSI14, ATR14, ADX14, BBWidth20, MACD 12/26/9, taker-buy CVD). |
| `v10_regime.py` | `MarketRegimeDetector.assess(btc_1h)` -> classifies `STRONG_TREND`, `SIDEWAYS_RANGE`, `HIGH_VOLATILITY`, or `LOW_LIQUIDITY_STALE` using BTC 1H ADX(14), EMA20/50 alignment & slope, and ATR percentile. |
| `v10_engines.py` | **Engine 1 (`SMCPullbackEngine`):** 1H trend + 15M BOS/CHoCH/sweep/FVG + 5M EMA20 trigger.<br>**Engine 2 (`InstitutionalBreakoutEngine`):** 146+ pair universe scan, 4H squeeze, 1H retest/breakout, OI/funding & orderbook spread check. |
| `v10_engine3_swing.py` | **Engine 3 (`SwingTrendEngine`):** 1W + 1D + 4H Fibonacci + 1H pullback + MACD swing trend follower (`to_candidate_signal()`). |
| `v10_prebreakout.py` | `PreBreakoutDetector`: Spot + Futures early accumulation & volatility compression watchlist (discovery only; does not place orders). |
| `v10_risk.py` | `SignalFusionCoordinator` (conflict resolution, `min_trade_score=75`, in-memory `seen_signal_ids`) + `PortfolioRiskManager` (position sizing, `max_open_positions=5`, `2%` aggregate risk, `2%` daily / `5%` weekly loss circuit breakers, correlated majors cap of 2). |
| `v10_analytics.py` | `AuditLogger` (rolling 400-entry JSON log in `v10_audit_log.json`) + `run_v10_ablation_backtest()`. |
| `negative_funding_radar.py` | `NegativeFundingRadar`: 5s continuous scanner for negative funding across all Binance USDT-M perpetuals + OHLC klines/funding history API. |

---

## 4. Persistent State & Storage
Currently **no SQL database** exists. State is stored in flat JSON files (atomic `.tmp` + `os.replace`):
- `bot_config.json` — runtime `risk_pct`, `leverage`, `margin_type`, `kill_switch`
- `v10_risk_state.json` — daily/weekly equity windows, `consecutive_losses`, `paused_reason`
- `v10_audit_log.json` — last 400 audit events (`TRADE_EXECUTED`, `SIGNALS_REJECTED`, `RISK_GATE_BLOCKED`, `SL_RESTORED`, `ENTRY_FAILED`)
- `live_status.json` — latest cycle snapshot read by `web_server.py`
- `v10_prebreakout_history.json` — pre-breakout discovery replay state

---

## 5. Backtesting vs Live Separation
- **Legacy Backtester (`backtest_engine.py`, `modules.py`, `regime.py`, `indicators.py`, `config.py`):** Simulates Phase-1 `ModuleA` (Trend Pullback) and `ModuleB` (Range Trading) on cached parquet files (`data_cache/SOLUSDT_*.parquet`, `INJUSDT_*.parquet`).
- **V10 Ablation Backtester (`v10_analytics.py`):** Lightweight `1h` ablation test on 5 majors.
- **Note:** Live `ProTraderV10Bot` uses `v10_engines.py` + `v10_engine3_swing.py`, which are distinct from `modules.py` (`ModuleA`/`ModuleB`).
