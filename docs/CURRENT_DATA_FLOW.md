# Current Data Flow — T.R Technology Trading Bot (Step 01)

## 1. Live Cycle Data Flow (`ProTraderV10Bot.run_cycle()`, every 1 minute)

```text
[1] Runtime Config & Account State
    ├── _load_runtime_config()        <- bot_config.json (risk_pct, leverage, margin_type, kill_switch)
    ├── client.get_usdt_wallet_balance() <- GET /fapi/v2/balance
    └── client.get_open_positions()      <- GET /fapi/v2/positionRisk (positionAmt != 0)
            │
            ▼
[2] Active Position Management (if open_pos)
    └── manage_active_positions(open_pos)
            ├── GET /fapi/v1/openAlgoOrders
            ├── Restore missing SL (1.2% emergency SL)
            ├── Profit >= +0.80%: shift SL to +0.15% BE
            └── Profit >= +1.50%: trail SL via 15m swing low/high
            │
            ▼
[3] Shared Market Regime Detection
    ├── client.fetch_klines("BTCUSDT", "1h", limit=80)  (drops active unclosed bar)
    └── MarketRegimeDetector.assess(btc_1h)             -> RegimeAssessment
            │
            ▼
[4] Multi-Engine Candidate Generation
    ├── Engine 2: engine2.scan_universe(regime, max_candidates=35)
    │       ├── GET /fapi/v1/ticker/24hr -> liquidity/gainer/loser/squeeze pool
    │       ├── 4H / 1H / 15M klines + fetch_oi_and_funding() + fetch_book_quality()
    │       └── Outputs CandidateSignal[] + squeezes[] + pool_symbols[]
    ├── Engine 1: engine1.evaluate(sym, regime) on top 15 pool_symbols
    └── Engine 3: engine3.evaluate(sym, regime.btc_trend) on top 20 pool_symbols
            │
            ▼
[5] Signal Fusion & Filtering
    └── SignalFusionCoordinator.fuse(all_candidates, open_symbols)
            ├── Reject opposite-direction engine conflicts (CONFLICT_OPPOSITE_ENGINES)
            ├── Reject in-memory seen_signal_ids (DUPLICATE_SIGNAL_ID)
            ├── Reject already-open symbols (ALREADY_OPEN_POSITION)
            ├── Reject score < 75 (WATCH_ONLY_SCORE_*)
            └── Log rejected[:10] -> v10_audit_log.json
            │
            ▼
[6] Portfolio Risk Gate & Order Execution (unless kill_switch=True)
    └── PortfolioRiskManager.can_open_trade(sig, open_pos, equity, regime)
            ├── Circuit breakers: daily 2%, weekly 5%, 3 consecutive losses
            ├── Max 5 open positions, max 2 correlated majors same direction
            ├── Aggregate open risk cap 2.00%
            └── If APPROVED -> execute_trade(sig, equity, risk_pct, cfg)
                    ├── set_margin_type() + set_leverage()
                    ├── place_market_order()         -> POST /fapi/v1/order
                    ├── place_stop_loss_algo()       -> POST /fapi/v1/algoOrder (100% qty)
                    └── place_take_profit_limit()    -> TP1 (50% @ 1.8R), TP2 (30% @ 3.5R)
            │
            ▼
[7] Discovery & Dashboard Export
    ├── prebreakout.scan(regime, btc_1h)             -> v10_prebreakout_history.json
    └── _export_live_status()                        -> live_status.json
            │
            ▼
[8] Web Dashboard & APIs (`web_server.py`)
    ├── GET /api/live             <- Binance account/positions/trades + live_status.json
    ├── GET /api/report           <- 30d Binance userTrades/income + prebreakout replay
    ├── GET /api/negative-funding <- NegativeFundingRadar (5s background scanner)
    ├── GET /api/funding-history  <- Binance /fapi/v1/fundingRate + /fapi/v1/klines
    └── POST /api/chat            <- Password-protected manual commands (close, sl, config)
```

---

## 2. Look-Ahead Bias & Data Integrity Notes
- `BinanceV10Client.fetch_klines()` explicitly drops the active unclosed candle (`df.iloc[:-1]`), preventing look-ahead bias on indicator calculations.
- Missing `depth` or `openInterestHist`/`premiumIndex` feeds return `available=False` rather than inventing values.
- **Gap:** Rejected signals are only logged as `count` + first 10 summary items in `v10_audit_log.json` (truncated at 400 total entries), without full OHLCV/indicator snapshots.
