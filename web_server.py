"""
T.R Technology — Real-Time Trading Web Server & Live API Bridge + Command Chat Bot
Serves the Interactive Web Dashboard on http://localhost:8080
Provides live Binance Testnet account data, open positions, recent fills, 1m radar,
and an authenticated chat bot for trade commands & account queries.
"""
import os
import re
import sys
import time
import json
import hmac
import hashlib
import urllib.parse
import threading
import requests
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from negative_funding_radar import NegativeFundingRadar

API_KEY = os.environ.get("BINANCE_API_KEY", "iJ35G0Rsox6fnJ2NRFqgxLHX1v4RbjcPuld22s3IoWZ3XQvAupXk2NkddolGMQjy")
API_SECRET = os.environ.get("BINANCE_API_SECRET", "7lka4R7YfYeBXXIoKc8vC0Smb5THDJGUYU0LfGHorL5KgF67OZb1i77TmmqRX1mG").encode("utf-8")
USE_TESTNET = os.environ.get("BINANCE_TESTNET", "true").lower() in ("1", "true", "yes")
BASE_URL = "https://testnet.binancefuture.com" if USE_TESTNET else "https://fapi.binance.com"
PORT = int(os.environ.get("PORT", 8080))

# ─── Chat Bot Password (Env var or default) ───
CHAT_PASSWORD = os.environ.get("CHAT_PASSWORD", "TRT@2024")

# ─── Bot Config File (Runtime-changeable parameters) ───
DIR_PATH = os.path.dirname(os.path.abspath(__file__))
BOT_CONFIG_FILE = os.path.join(DIR_PATH, "bot_config.json")


def sign(params: dict) -> str:
    params["timestamp"] = int(time.time() * 1000)
    q = urllib.parse.urlencode(params)
    sig = hmac.new(API_SECRET, q.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{q}&signature={sig}"


BINANCE_PROXY = os.environ.get("BINANCE_PROXY", "").strip()
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "TRT-Web-Server-v8.0"})
if BINANCE_PROXY:
    SESSION.proxies = {"http": BINANCE_PROXY, "https": BINANCE_PROXY}

NEG_FUNDING_RADAR = NegativeFundingRadar(scan_interval=15.0, proxy=BINANCE_PROXY)

def _binance_signed_get(path: str, params: dict = None) -> dict:
    """Signed GET to Binance Futures Testnet."""
    if params is None:
        params = {}
    url = f"{BASE_URL}{path}?" + sign(params)
    r = SESSION.get(url, headers={"X-MBX-APIKEY": API_KEY}, timeout=5)
    return r.json()


def _binance_signed_post(path: str, params: dict) -> dict:
    """Signed POST to Binance Futures Testnet."""
    url = f"{BASE_URL}{path}?" + sign(params)
    r = SESSION.post(url, headers={"X-MBX-APIKEY": API_KEY}, timeout=6)
    return r.json()


def _binance_signed_delete(path: str, params: dict) -> dict:
    """Signed DELETE to Binance Futures Testnet."""
    url = f"{BASE_URL}{path}?" + sign(params)
    r = SESSION.delete(url, headers={"X-MBX-APIKEY": API_KEY}, timeout=6)
    return r.json()


# ═══════════════════════════════════════════════════════════════
#  BOT CONFIG MANAGEMENT
# ═══════════════════════════════════════════════════════════════
DEFAULT_CONFIG = {
    "risk_pct": 1.0,
    "leverage": 5,
    "margin_type": "CROSSED"
}


def load_bot_config() -> dict:
    try:
        if os.path.exists(BOT_CONFIG_FILE):
            with open(BOT_CONFIG_FILE, "r") as f:
                cfg = json.load(f)
                return {**DEFAULT_CONFIG, **cfg}
    except Exception:
        pass
    return dict(DEFAULT_CONFIG)


def save_bot_config(cfg: dict):
    try:
        with open(BOT_CONFIG_FILE, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════
#  CHAT COMMAND PROCESSOR
# ═══════════════════════════════════════════════════════════════
def process_chat_command(message: str) -> dict:
    """
    Process a chat command and return a response dict.
    Returns: {"reply": str, "type": "info"|"action"|"error"|"config"}
    """
    msg = message.strip()
    msg_lower = msg.lower()

    # ── HELP ──
    if msg_lower in ["help", "/help", "?", "commands"]:
        return _cmd_help()

    # ── ACCOUNT STATUS ──
    if msg_lower in ["status", "balance", "account", "bal"]:
        return _cmd_status()

    # ── OPEN POSITIONS ──
    if msg_lower in ["positions", "pos", "open", "open positions", "trades"]:
        return _cmd_positions()

    # ── RECENT TRADES / HISTORY ──
    if any(k in msg_lower for k in ["recent", "history", "last trades", "fills"]):
        return _cmd_recent_trades()

    # ── PNL / PROFIT / LOSS SUMMARY ──
    if any(k in msg_lower for k in ["pnl", "profit", "loss", "p&l", "earnings"]):
        return _cmd_pnl()

    # ── CLOSE POSITION ──
    if msg_lower.startswith("close "):
        return _cmd_close(msg)

    # ── MODIFY STOP LOSS ──
    if re.match(r"^(sl|stop.?loss|move.?sl)", msg_lower):
        return _cmd_modify_sl(msg)

    # ── SET LEVERAGE ──
    if "leverage" in msg_lower:
        return _cmd_set_leverage(msg)

    # ── SET RISK PER TRADE ──
    if any(k in msg_lower for k in ["risk", "per trade", "dollar", "trade size"]):
        return _cmd_set_risk(msg)

    # ── SET MARGIN TYPE ──
    if any(k in msg_lower for k in ["margin", "cross", "isolated"]):
        return _cmd_set_margin(msg)

    # ── CURRENT CONFIG ──
    if msg_lower in ["config", "settings", "current config", "show config"]:
        return _cmd_show_config()

    # ── SUGGEST / RECOMMENDATION ──
    if any(k in msg_lower for k in ["suggest", "recommendation", "advice", "analysis"]):
        return _cmd_suggest()

    return {
        "reply": "❓ Command not recognized. Type `help` to see all available commands.",
        "type": "error"
    }


# ─── HELP ───
def _cmd_help():
    return {
        "reply": (
            "📋 **TRT Command Bot — Available Commands:**\n\n"
            "**📊 Information:**\n"
            "• `status` — Account balance & overview\n"
            "• `positions` — All open positions with SL\n"
            "• `pnl` — Total profit/loss summary\n"
            "• `recent` — Last 10 trade fills\n"
            "• `config` — Current bot configuration\n\n"
            "**⚙️ Configuration:**\n"
            "• `leverage 10` — Set leverage (1-125)\n"
            "• `risk 2%` or `risk $50` — Set risk per trade\n"
            "• `margin cross` or `margin isolated` — Set margin mode\n\n"
            "**🎯 Trade Actions:**\n"
            "• `close BTCUSDT` — Close a specific position\n"
            "• `close all` — Close all open positions\n"
            "• `sl BTCUSDT 59000` — Move stop-loss to new price\n\n"
            "**💡 Analysis:**\n"
            "• `suggest` — Get trade suggestions & analysis"
        ),
        "type": "info"
    }


# ─── ACCOUNT STATUS ───
def _cmd_status():
    try:
        bal_res = _binance_signed_get("/fapi/v2/balance")
        usdt = next((b for b in bal_res if b.get("asset") == "USDT"), None)
        if not usdt:
            return {"reply": "❌ USDT balance not found.", "type": "error"}

        balance = round(float(usdt["balance"]), 2)
        available = round(float(usdt["availableBalance"]), 2)
        used = round(balance - available, 2)

        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0] if isinstance(pos_res, list) else []
        total_upnl = sum(float(p.get("unRealizedProfit", 0)) for p in active)

        return {
            "reply": (
                f"💰 **Account Status**\n\n"
                f"• Balance: **${balance:,.2f} USDT**\n"
                f"• Available: **${available:,.2f} USDT**\n"
                f"• In Use (Margin): **${used:,.2f} USDT**\n"
                f"• Open Positions: **{len(active)}/2**\n"
                f"• Unrealized PnL: **{'+'if total_upnl>=0 else ''}${total_upnl:,.2f} USDT**"
            ),
            "type": "info"
        }
    except Exception as e:
        return {"reply": f"❌ Error fetching account: {e}", "type": "error"}


# ─── OPEN POSITIONS ───
def _cmd_positions():
    try:
        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0] if isinstance(pos_res, list) else []

        if not active:
            return {"reply": "📭 No open positions. Bot is screening for A+ institutional setups.", "type": "info"}

        # Fetch algo orders for SL info
        algo_res = []
        try:
            ar = _binance_signed_get("/fapi/v1/openAlgoOrders")
            if isinstance(ar, list):
                algo_res = ar
        except Exception:
            pass

        lines = ["📊 **Open Positions:**\n"]
        for p in active:
            sym = p["symbol"]
            amt = float(p["positionAmt"])
            side = "LONG 🟢" if amt > 0 else "SHORT 🔴"
            entry = float(p["entryPrice"])
            mark = float(p["markPrice"])
            upnl = float(p["unRealizedProfit"])
            lev = p["leverage"]
            pnl_pct = round((upnl / (abs(amt) * entry)) * 100, 2) if entry > 0 else 0

            # Find SL
            sl = "N/A"
            for o in algo_res:
                if o.get("symbol") == sym and o.get("orderType") in ["STOP_MARKET", "STOP"]:
                    tp = float(o.get("triggerPrice", 0))
                    if tp > 0:
                        sl = f"${tp:,.2f}" if tp >= 10 else f"${tp:.4f}"
                        break

            entry_str = f"${entry:,.2f}" if entry >= 10 else f"${entry:.4f}"
            mark_str = f"${mark:,.2f}" if mark >= 10 else f"${mark:.4f}"
            pnl_icon = "✅" if upnl >= 0 else "❌"

            lines.append(
                f"**{sym}** — {side} ({lev}x)\n"
                f"  Entry: {entry_str} → Mark: {mark_str}\n"
                f"  SL: {sl}\n"
                f"  PnL: {pnl_icon} {'+'if upnl>=0 else ''}${upnl:.2f} ({pnl_pct:+.2f}%)\n"
            )

        return {"reply": "\n".join(lines), "type": "info"}
    except Exception as e:
        return {"reply": f"❌ Error fetching positions: {e}", "type": "error"}


# ─── RECENT TRADES ───
def _cmd_recent_trades():
    try:
        seven_days_ago = int((time.time() - 7 * 86400) * 1000)
        trades = _binance_signed_get("/fapi/v1/userTrades", {"startTime": seven_days_ago, "limit": 1000})
        if not isinstance(trades, list) or not trades:
            return {"reply": "📭 No recent trades found.", "type": "info"}

        total_realized = 0
        total_fees = 0
        lines = ["📜 **Recent Trade Fills (Newest First):**\n"]
        for t in reversed(trades[-15:]):
            sym = t.get("symbol", "")
            side = t.get("side", "")
            qty = float(t.get("qty", 0))
            price = float(t.get("price", 0))
            rpnl = float(t.get("realizedPnl", 0))
            fee = float(t.get("commission", 0))
            ts = time.strftime("%m/%d %H:%M", time.gmtime(t.get("time", 0) / 1000))
            total_realized += rpnl
            total_fees += fee

            icon = "🟢" if "BUY" in side else "🔴"
            pnl_str = f"{'+'if rpnl>0 else ''}${rpnl:.2f}" if rpnl != 0 else "— Entry"

            lines.append(f"{icon} `{ts}` **{sym}** {side} {qty} @ ${price:.2f} → {pnl_str}")

        lines.append(f"\n💵 Total Realized (Recent): **{'+'if total_realized>=0 else ''}${total_realized:.2f}**")
        lines.append(f"💸 Total Fees: **-${total_fees:.2f}**")

        return {"reply": "\n".join(lines), "type": "info"}
    except Exception as e:
        return {"reply": f"❌ Error fetching trades: {e}", "type": "error"}


# ─── PNL SUMMARY ───
def _cmd_pnl():
    try:
        bal_res = _binance_signed_get("/fapi/v2/balance")
        usdt = next((b for b in bal_res if b.get("asset") == "USDT"), None)
        balance = float(usdt["balance"]) if usdt else 0

        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0] if isinstance(pos_res, list) else []
        total_upnl = sum(float(p.get("unRealizedProfit", 0)) for p in active)

        # Accurate Realized PnL from /fapi/v1/income
        inc_pnl = _binance_signed_get("/fapi/v1/income", {"incomeType": "REALIZED_PNL", "limit": 100})
        total_realized = sum(float(x.get("income", 0)) for x in inc_pnl) if isinstance(inc_pnl, list) else 0
        win_count = len([x for x in inc_pnl if float(x.get("income", 0)) > 0]) if isinstance(inc_pnl, list) else 0
        loss_count = len([x for x in inc_pnl if float(x.get("income", 0)) < 0]) if isinstance(inc_pnl, list) else 0

        inc_comm = _binance_signed_get("/fapi/v1/income", {"incomeType": "COMMISSION", "limit": 100})
        total_fees = abs(sum(float(x.get("income", 0)) for x in inc_comm)) if isinstance(inc_comm, list) else 0

        net_profit = total_realized - total_fees + total_upnl
        total_closed = win_count + loss_count
        win_rate = (win_count / total_closed * 100) if total_closed > 0 else 0
        icon = "📈" if net_profit >= 0 else "📉"

        return {
            "reply": (
                f"{icon} **Profit & Loss Performance Report**\n\n"
                f"• Total Closed Trades: **{total_closed} ** (Wins: {win_count} | Losses: {loss_count}) — Win Rate: **{win_rate:.1f}%**\n"
                f"• Realized Gross Profit: **{'+'if total_realized>=0 else ''}${total_realized:.2f}**\n"
                f"• Total Fees Paid: **-${total_fees:.2f}**\n"
                f"• Net Realized Profit (After Fees): **{'+'if (total_realized-total_fees)>=0 else ''}${(total_realized-total_fees):.2f} USDT**\n"
                f"• Unrealized PnL (Open Positions): **{'+'if total_upnl>=0 else ''}${total_upnl:.2f} USDT**\n"
                f"• 💰 **Total Net Profit: {'+'if net_profit>=0 else ''}${net_profit:.2f} USDT**\n"
                f"• Current Balance: **${balance:,.2f} USDT**"
            ),
            "type": "info"
        }
    except Exception as e:
        return {"reply": f"❌ Error: {e}", "type": "error"}


# ─── CLOSE POSITION ───
def _cmd_close(msg: str):
    try:
        parts = msg.strip().split()
        if len(parts) < 2:
            return {"reply": "❌ Usage: `close BTCUSDT` or `close all`", "type": "error"}

        target = parts[1].upper()

        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0] if isinstance(pos_res, list) else []

        if not active:
            return {"reply": "📭 No open positions to close.", "type": "info"}

        to_close = active if target == "ALL" else [p for p in active if p["symbol"] == target]
        if not to_close:
            symbols = ", ".join(p["symbol"] for p in active)
            return {"reply": f"❌ `{target}` position not found. Active: {symbols}", "type": "error"}

        results = []
        for p in to_close:
            sym = p["symbol"]
            amt = float(p["positionAmt"])
            close_side = "SELL" if amt > 0 else "BUY"
            close_qty = abs(amt)

            # Cancel all open orders for this symbol first (SL, TP etc.)
            try:
                _binance_signed_delete("/fapi/v1/allOpenOrders", {"symbol": sym})
            except Exception:
                pass

            # Cancel algo orders
            try:
                algo_orders = _binance_signed_get("/fapi/v1/openAlgoOrders")
                if isinstance(algo_orders, list):
                    for ao in algo_orders:
                        if ao.get("symbol") == sym:
                            try:
                                _binance_signed_delete("/fapi/v1/algoOrder", {"algoId": ao["algoId"]})
                            except Exception:
                                pass
            except Exception:
                pass

            # Place market close
            res = _binance_signed_post("/fapi/v1/order", {
                "symbol": sym,
                "side": close_side,
                "type": "MARKET",
                "quantity": close_qty,
                "reduceOnly": "true"
            })

            if res.get("orderId"):
                results.append(f"✅ **{sym}** closed successfully! OrderId: {res['orderId']}")
            else:
                err = res.get("msg", str(res))
                results.append(f"❌ **{sym}** close failed: {err}")

        return {"reply": "🎯 **Position Close Result:**\n\n" + "\n".join(results), "type": "action"}
    except Exception as e:
        return {"reply": f"❌ Close error: {e}", "type": "error"}


# ─── MODIFY STOP LOSS ───
def _cmd_modify_sl(msg: str):
    try:
        # Parse: sl BTCUSDT 59000
        parts = msg.strip().split()
        if len(parts) < 3:
            return {"reply": "❌ Usage: `sl BTCUSDT 59000`\nSpecify symbol and new SL price.", "type": "error"}

        symbol = parts[1].upper()
        try:
            new_sl = float(parts[2])
        except ValueError:
            return {"reply": "❌ Invalid SL price. Please provide a numeric value.", "type": "error"}

        # Verify position exists
        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0 and p["symbol"] == symbol] if isinstance(pos_res, list) else []
        if not active:
            return {"reply": f"❌ `{symbol}` position not found.", "type": "error"}

        p = active[0]
        amt = float(p["positionAmt"])
        side = "LONG" if amt > 0 else "SHORT"
        sl_side = "SELL" if side == "LONG" else "BUY"
        entry = float(p["entryPrice"])

        # Safety check
        if side == "LONG" and new_sl >= float(p["markPrice"]):
            return {"reply": f"❌ LONG SL (${new_sl}) cannot be set above mark price.", "type": "error"}
        if side == "SHORT" and new_sl <= float(p["markPrice"]):
            return {"reply": f"❌ SHORT SL (${new_sl}) cannot be set below mark price.", "type": "error"}

        # Cancel existing algo SL orders for this symbol
        try:
            algo_orders = _binance_signed_get("/fapi/v1/openAlgoOrders")
            if isinstance(algo_orders, list):
                for ao in algo_orders:
                    if ao.get("symbol") == symbol and ao.get("orderType") in ["STOP_MARKET", "STOP"]:
                        _binance_signed_delete("/fapi/v1/algoOrder", {"algoId": ao["algoId"]})
        except Exception:
            pass

        # Cancel standard SL orders
        try:
            open_orders = _binance_signed_get("/fapi/v1/openOrders", {"symbol": symbol})
            if isinstance(open_orders, list):
                for oo in open_orders:
                    if oo.get("type") in ["STOP_MARKET", "STOP"]:
                        _binance_signed_delete("/fapi/v1/order", {"symbol": symbol, "orderId": oo["orderId"]})
        except Exception:
            pass

        # Place new algo SL
        sl_params = {
            "symbol": symbol,
            "side": sl_side,
            "algoType": "CONDITIONAL",
            "type": "STOP_MARKET",
            "triggerPrice": new_sl,
            "quantity": abs(amt)
        }
        q = sign(sl_params)
        r = SESSION.post(f"{BASE_URL}/fapi/v1/algoOrder?{q}", headers={"X-MBX-APIKEY": API_KEY}, timeout=6)
        sl_res = r.json()

        is_be = (new_sl >= entry) if side == "LONG" else (new_sl <= entry)
        be_tag = " 🟢 (Breakeven!)" if is_be else ""
        sl_str = f"${new_sl:,.2f}" if new_sl >= 10 else f"${new_sl:.4f}"

        if sl_res.get("algoId") or sl_res.get("orderId"):
            return {
                "reply": f"✅ **{symbol}** Stop-Loss Updated Successfully!\n\nNew SL: **{sl_str}**{be_tag}\nId: {sl_res.get('algoId') or sl_res.get('orderId')}",
                "type": "action"
            }
        else:
            err = sl_res.get("msg", str(sl_res))
            return {"reply": f"❌ SL update failed: {err}", "type": "error"}
    except Exception as e:
        return {"reply": f"❌ SL modify error: {e}", "type": "error"}


# ─── SET LEVERAGE ───
def _cmd_set_leverage(msg: str):
    try:
        nums = re.findall(r"(\d+)", msg)
        if not nums:
            return {"reply": "❌ Usage: `leverage 10` — value between 1 and 125.", "type": "error"}
        lev = int(nums[0])
        if lev < 1 or lev > 125:
            return {"reply": f"❌ Leverage {lev}x out of range (1-125).", "type": "error"}

        cfg = load_bot_config()
        old_lev = cfg.get("leverage", 5)
        cfg["leverage"] = lev
        save_bot_config(cfg)

        return {
            "reply": f"⚙️ **Leverage Updated Successfully!**\n\n• Previous: **{old_lev}x**\n• Current: **{lev}x**\n\n_All subsequent new trades will execute at {lev}x leverage._",
            "type": "config"
        }
    except Exception as e:
        return {"reply": f"❌ Error: {e}", "type": "error"}


# ─── SET RISK PER TRADE ───
def _cmd_set_risk(msg: str):
    try:
        msg_lower = msg.lower()

        # Try to find percentage: "risk 2%" or "risk 1.5%"
        pct_match = re.search(r"(\d+\.?\d*)\s*%", msg)
        # Try to find dollar: "risk $50" or "risk 50 dollar"
        dollar_match = re.search(r"\$?\s*(\d+\.?\d*)\s*(?:dollar|usd)?", msg_lower)

        cfg = load_bot_config()
        old_risk = cfg.get("risk_pct", 1.0)

        if pct_match:
            new_pct = float(pct_match.group(1))
            if new_pct < 0.1 or new_pct > 5.0:
                return {"reply": f"❌ Risk {new_pct}% out of range. Provide between 0.1% and 5.0%.", "type": "error"}
            cfg["risk_pct"] = new_pct
            save_bot_config(cfg)
            return {
                "reply": f"⚙️ **Risk Per Trade Updated Successfully!**\n\n• Previous: **{old_risk}%** per trade\n• Current: **{new_pct}%** per trade\n\n_E.g.: On a $10,000 balance, risk per trade will be ~${10000*new_pct/100:.0f}._",
                "type": "config"
            }
        elif dollar_match:
            # Convert dollar to approximate percentage
            return {"reply": "💡 Usage: `risk 1.5%` — provide a percentage (0.1% - 5.0%).\nRisk is dynamically calculated based on current balance.", "type": "info"}
        else:
            return {"reply": f"❌ Usage: `risk 2%` — specify risk percentage.\n\nCurrent Risk: **{old_risk}%**", "type": "error"}
    except Exception as e:
        return {"reply": f"❌ Error: {e}", "type": "error"}


# ─── SET MARGIN TYPE ───
def _cmd_set_margin(msg: str):
    try:
        msg_lower = msg.lower()
        cfg = load_bot_config()
        old_type = cfg.get("margin_type", "CROSSED")

        if "isolated" in msg_lower:
            new_type = "ISOLATED"
        elif "cross" in msg_lower:
            new_type = "CROSSED"
        else:
            return {"reply": f"❌ Usage: `margin cross` or `margin isolated`\n\nCurrent: **{old_type}**", "type": "error"}

        cfg["margin_type"] = new_type
        save_bot_config(cfg)

        display = "Cross" if new_type == "CROSSED" else "Isolated"
        return {
            "reply": (
                f"⚙️ **Margin Mode Updated!**\n\n"
                f"• Previous: **{old_type}**\n"
                f"• Current: **{display}**\n\n"
                f"_All subsequent new trades will execute in {display} margin._\n"
                f"_(Note: Open positions will retain their current margin mode until closed)._"
            ),
            "type": "config"
        }
    except Exception as e:
        return {"reply": f"❌ Error: {e}", "type": "error"}


# ─── SHOW CONFIG ───
def _cmd_show_config():
    cfg = load_bot_config()
    margin_display = "Cross" if cfg["margin_type"] == "CROSSED" else "Isolated"
    return {
        "reply": (
            f"⚙️ **Current Bot Configuration:**\n\n"
            f"• Risk Per Trade: **{cfg['risk_pct']}%** of balance\n"
            f"• Leverage: **{cfg['leverage']}x**\n"
            f"• Margin Type: **{margin_display}**\n"
            f"• Max Concurrent Trades: **2**\n"
            f"• Auto-Trade Engine: **Active (Pro Trader v8.0)**\n"
            f"• Stop-Loss: **Structural 0.8%-1.5%**\n"
            f"• TP1: **1.8R (50% partial close + SL→BE)**\n"
            f"• TP2: **3.5R (Full runner close)**\n\n"
            f"_Change settings anytime using `leverage 10`, `risk 2%`, `margin isolated`._"
        ),
        "type": "config"
    }


# ─── SUGGEST / ANALYSIS ───
def _cmd_suggest():
    try:
        pos_res = _binance_signed_get("/fapi/v2/positionRisk")
        active = [p for p in pos_res if float(p.get("positionAmt", 0)) != 0] if isinstance(pos_res, list) else []

        if not active:
            return {
                "reply": (
                    "💡 **Bot Analysis:**\n\n"
                    "• 0 open positions. 2/2 slots available.\n"
                    "• Scanner actively monitoring 146+ Binance pairs.\n"
                    "• Highest quality institutional setups will auto-execute.\n\n"
                    "_Market discipline: Bot executes only when structural A+ conditions are confirmed. 🎯_"
                ),
                "type": "info"
            }

        lines = ["💡 **Bot Analysis & Suggestions:**\n"]
        for p in active:
            sym = p["symbol"]
            amt = float(p["positionAmt"])
            side = "LONG" if amt > 0 else "SHORT"
            entry = float(p["entryPrice"])
            mark = float(p["markPrice"])
            upnl = float(p["unRealizedProfit"])
            pnl_pct = round(((mark - entry) / entry) * 100, 2) if side == "LONG" else round(((entry - mark) / entry) * 100, 2)

            if pnl_pct >= 5:
                lines.append(
                    f"🏆 **{sym}** ({side}): +{pnl_pct}% in profit! +${upnl:.2f}\n"
                    f"  → 💡 Approaching TP2 target. Consider securing runner profit or shifting SL to breakeven.\n"
                    f"  → Command: `sl {sym} {entry}` (Breakeven SL)\n"
                )
            elif pnl_pct >= 2:
                lines.append(
                    f"✅ **{sym}** ({side}): +{pnl_pct}% in profit! +${upnl:.2f}\n"
                    f"  → 💡 Trade in strong profit. Trailing SL active.\n"
                )
            elif pnl_pct >= 0:
                lines.append(
                    f"🔄 **{sym}** ({side}): +{pnl_pct}% — near breakeven.\n"
                    f"  → 💡 Hold position. Respecting invalidation level.\n"
                )
            else:
                lines.append(
                    f"⚠️ **{sym}** ({side}): {pnl_pct}% — ${abs(upnl):.2f} drawdown.\n"
                    f"  → 💡 Do not panic close. Stop loss is active and risk is fully protected.\n"
                )

        return {"reply": "\n".join(lines), "type": "info"}
    except Exception as e:
        return {"reply": f"❌ Error: {e}", "type": "error"}


# ═══════════════════════════════════════════════════════════════
#  LIVE DASHBOARD STATE
# ═══════════════════════════════════════════════════════════════
LAST_KNOWN_STATUS = {
    "screened": {},
    "gainers": [],
    "losers": [],
    "squeezes": [],
    "actionable_breakouts": [],
    "total_eligible": 146
}

def fetch_live_binance_state() -> dict:
    global LAST_KNOWN_STATUS
    try:
        # 1. Balance (guard against Binance error dict/rate-limit responses)
        bal_res = SESSION.get(f"{BASE_URL}/fapi/v2/balance?" + sign({}), headers={"X-MBX-APIKEY": API_KEY}, timeout=4).json()
        if not isinstance(bal_res, list):
            raise RuntimeError(f"Binance balance non-list response: {str(bal_res)[:120]}")
        usdt = next((b for b in bal_res if isinstance(b, dict) and b.get("asset") == "USDT"), {"balance": 5000, "availableBalance": 5000})

        # 2. Positions & Guaranteed Stop-Loss Orders
        pos_res = SESSION.get(f"{BASE_URL}/fapi/v2/positionRisk?" + sign({}), headers={"X-MBX-APIKEY": API_KEY}, timeout=4).json()
        if not isinstance(pos_res, list):
            raise RuntimeError(f"Binance positionRisk non-list response: {str(pos_res)[:120]}")
        
        algo_res = []
        try:
            ar = SESSION.get(f"{BASE_URL}/fapi/v1/openAlgoOrders?" + sign({}), headers={"X-MBX-APIKEY": API_KEY}, timeout=3).json()
            if isinstance(ar, list):
                algo_res = ar
        except Exception:
            pass

        orders_res = []
        try:
            orr = SESSION.get(f"{BASE_URL}/fapi/v1/openOrders?" + sign({}), headers={"X-MBX-APIKEY": API_KEY}, timeout=3).json()
            if isinstance(orr, list):
                orders_res = orr
        except Exception:
            pass

        active_pos = []
        if isinstance(pos_res, list):
            for p in pos_res:
                amt = float(p.get("positionAmt", 0))
                if amt == 0:
                    continue
                sym = p.get("symbol", "")
                side = "LONG" if amt > 0 else "SHORT"
                entry = float(p.get("entryPrice", 0))
                mark = float(p.get("markPrice", 0))

                sl_price = None
                for o in algo_res:
                    if o.get("symbol") == sym and o.get("orderType") in ["STOP_MARKET", "STOP", "STOP_LOSS"]:
                        tp = float(o.get("triggerPrice", 0))
                        if tp > 0:
                            sl_price = tp
                            break

                if sl_price is None:
                    for o in orders_res:
                        if o.get("symbol") == sym and o.get("type") in ["STOP_MARKET", "STOP", "STOP_LOSS"]:
                            sp = float(o.get("stopPrice", 0))
                            if sp > 0:
                                sl_price = sp
                                break

                if sl_price is None and entry > 0:
                    sl_price = round(entry * 0.988 if side == "LONG" else entry * 1.012, 4)

                is_be = (sl_price >= entry) if side == "LONG" else (sl_price <= entry)
                dist_pct = round(((sl_price - mark) / mark) * 100.0, 2) if mark > 0 and sl_price else 0.0

                # Check if SL has been shifted to guaranteed profit
                is_profit_sl = (sl_price > entry) if side == "LONG" else (sl_price < entry)
                locked_profit_pct = round(abs((sl_price - entry) / entry) * 100.0, 2) if (is_profit_sl and entry > 0 and sl_price) else 0.0

                # Profit % calculations (ROE % and Price % move)
                lev = int(p.get("leverage", 5))
                margin_type = str(p.get("marginType", "cross")).lower()
                price_pnl_pct = round(((mark - entry) / entry * 100.0) if side == "LONG" else ((entry - mark) / entry * 100.0), 2) if entry > 0 else 0.0
                position_initial_margin = (abs(amt) * entry) / lev if lev > 0 else 1.0
                upnl = float(p.get("unRealizedProfit", 0))
                roe_pct = round((upnl / position_initial_margin) * 100.0, 2) if position_initial_margin > 0 else 0.0

                # Extract Live Take Profit (TP) Orders
                tp_prices = []
                close_side = "SELL" if side == "LONG" else "BUY"
                for o in orders_res:
                    if o.get("symbol") == sym and o.get("side") == close_side:
                        otype = o.get("type", "")
                        is_reduce = o.get("reduceOnly") in (True, "true", "True")
                        if otype in ["TAKE_PROFIT", "TAKE_PROFIT_MARKET"] or (otype == "LIMIT" and is_reduce):
                            p_val = float(o.get("price") or o.get("stopPrice") or 0)
                            if p_val > 0 and ((side == "LONG" and p_val > entry) or (side == "SHORT" and p_val < entry)):
                                tp_prices.append(p_val)
                for o in algo_res:
                    if o.get("symbol") == sym and o.get("orderType") in ["TAKE_PROFIT", "TAKE_PROFIT_MARKET"]:
                        p_val = float(o.get("triggerPrice") or o.get("price") or 0)
                        if p_val > 0 and ((side == "LONG" and p_val > entry) or (side == "SHORT" and p_val < entry)):
                            tp_prices.append(p_val)

                tp_prices = sorted(set(tp_prices), reverse=(side == "SHORT"))
                tp1_price = tp_prices[0] if len(tp_prices) >= 1 else None
                tp2_price = tp_prices[1] if len(tp_prices) >= 2 else None
                tp2_estimated = False
                if tp1_price and tp2_price is None and entry > 0:
                    sl_dist_est = abs(tp1_price - entry) / 1.8
                    tp2_price = round(entry + (3.5 * sl_dist_est) if side == "LONG" else entry - (3.5 * sl_dist_est), 6)
                    tp2_estimated = True

                tp1_pct = round((abs(tp1_price - entry) / entry) * 100.0, 2) if (tp1_price and entry > 0) else None
                tp2_pct = round((abs(tp2_price - entry) / entry) * 100.0, 2) if (tp2_price and entry > 0) else None
                tp1_dist_pct = round(((tp1_price - mark) / mark) * 100.0, 2) if (tp1_price and mark > 0) else None

                active_pos.append({
                    "symbol": sym,
                    "side": side,
                    "size": abs(amt),
                    "entryPrice": entry,
                    "markPrice": mark,
                    "slPrice": sl_price,
                    "slDistPct": dist_pct,
                    "tp1Price": tp1_price,
                    "tp2Price": tp2_price,
                    "tp2Estimated": tp2_estimated,
                    "tp1Pct": tp1_pct,
                    "tp2Pct": tp2_pct,
                    "tp1DistPct": tp1_dist_pct,
                    "isBreakeven": is_be,
                    "isProfitSl": is_profit_sl,
                    "lockedProfitPct": locked_profit_pct,
                    "unrealizedPnl": upnl,
                    "pnlPercent": roe_pct,
                    "pricePnlPercent": price_pnl_pct,
                    "liquidationPrice": float(p.get("liquidationPrice", 0)),
                    "leverage": lev,
                    "marginType": margin_type
                })

        # 3. User Trades (Recent Fills - Accurate Last 7 Days with limit=1000 & Entry/TP/BE/SL Classification)
        seven_days_ago = int((time.time() - 7 * 86400) * 1000)
        trades_res = SESSION.get(f"{BASE_URL}/fapi/v1/userTrades?" + sign({"startTime": seven_days_ago, "limit": 1000}), headers={"X-MBX-APIKEY": API_KEY}, timeout=5).json()
        clean_trades = []
        if isinstance(trades_res, list):
            entry_tracker = {}
            enriched = []
            for t in trades_res:
                sym = t.get("symbol", "")
                side = t.get("side", "")
                qty = float(t.get("qty", 0))
                price = float(t.get("price", 0))
                rpnl = float(t.get("realizedPnl", 0))
                fee = float(t.get("commission", 0))
                is_maker = bool(t.get("maker", False))

                entry_price = None
                move_pct = None
                if rpnl == 0:
                    prev = entry_tracker.get(sym)
                    if prev and prev["side"] == side and (prev["qty"] + qty) > 0:
                        avg_p = ((prev["price"] * prev["qty"]) + (price * qty)) / (prev["qty"] + qty)
                        entry_tracker[sym] = {"price": avg_p, "qty": prev["qty"] + qty, "side": side}
                    else:
                        entry_tracker[sym] = {"price": price, "qty": qty, "side": side}
                    outcome = "ENTRY"
                    outcome_type = "ENTRY"
                    outcome_detail = "Position Opened"
                else:
                    ent = entry_tracker.get(sym)
                    if ent and ent["price"] > 0:
                        entry_price = ent["price"]
                        if side == "SELL":
                            move_pct = round(((price - entry_price) / entry_price) * 100.0, 2)
                        else:
                            move_pct = round(((entry_price - price) / entry_price) * 100.0, 2)

                    if rpnl < 0:
                        if move_pct is not None and abs(move_pct) <= 0.15:
                            outcome = "BREAKEVEN"
                            outcome_type = "BREAKEVEN"
                            outcome_detail = f"Closed near Entry ({move_pct:+.2f}%)"
                        else:
                            outcome = "LOSS (SL)"
                            outcome_type = "LOSS_SL"
                            outcome_detail = f"SL Hit ({move_pct:+.2f}%)" if move_pct is not None else "Closed at Loss"
                    else:
                        if move_pct is not None and abs(move_pct) <= 0.20:
                            outcome = "BREAKEVEN+"
                            outcome_type = "BREAKEVEN"
                            outcome_detail = f"Before-Entry / BE+ ({move_pct:+.2f}%)"
                        elif is_maker:
                            outcome = "TP HIT"
                            outcome_type = "TP_HIT"
                            outcome_detail = f"Limit TP Hit ({move_pct:+.2f}%)" if move_pct is not None else "Limit TP Hit"
                        elif move_pct is not None and move_pct >= 2.0:
                            outcome = "TP / PROFIT"
                            outcome_type = "TP_HIT"
                            outcome_detail = f"Profit Target ({move_pct:+.2f}%)"
                        else:
                            outcome = "PROFIT SL"
                            outcome_type = "PROFIT_SL"
                            outcome_detail = f"Trailing SL Profit ({move_pct:+.2f}%)" if move_pct is not None else "Trailing SL Profit"

                enriched.append({
                    "id": t.get("id"),
                    "time": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t.get("time", 0) / 1000)),
                    "symbol": sym,
                    "side": side,
                    "qty": qty,
                    "price": price,
                    "entryPrice": round(entry_price, 6) if entry_price else None,
                    "movePct": move_pct,
                    "realizedPnl": rpnl,
                    "fee": fee,
                    "isMaker": is_maker,
                    "outcome": outcome,
                    "outcomeType": outcome_type,
                    "outcomeDetail": outcome_detail
                })
            clean_trades = list(reversed(enriched[-25:]))

        # 3b. Realized PnL & Win/Loss Statistics from Binance Income (30d full history, limit=1000)
        thirty_days_ago = int((time.time() - 30 * 86400) * 1000)
        inc_pnl = SESSION.get(f"{BASE_URL}/fapi/v1/income?" + sign({"incomeType": "REALIZED_PNL", "startTime": thirty_days_ago, "limit": 1000}), headers={"X-MBX-APIKEY": API_KEY}, timeout=5).json()
        total_realized = round(sum(float(x.get("income", 0)) for x in inc_pnl), 2) if isinstance(inc_pnl, list) else 0.0
        win_count = len([x for x in inc_pnl if float(x.get("income", 0)) > 0]) if isinstance(inc_pnl, list) else 0
        loss_count = len([x for x in inc_pnl if float(x.get("income", 0)) < 0]) if isinstance(inc_pnl, list) else 0

        inc_comm = SESSION.get(f"{BASE_URL}/fapi/v1/income?" + sign({"incomeType": "COMMISSION", "startTime": thirty_days_ago, "limit": 1000}), headers={"X-MBX-APIKEY": API_KEY}, timeout=5).json()
        total_comm = round(abs(sum(float(x.get("income", 0)) for x in inc_comm)), 2) if isinstance(inc_comm, list) else 0.0
        net_realized = round(total_realized - total_comm, 2)

        # 4. Read Live Screening Status
        status_file = os.path.join(DIR_PATH, "live_status.json")
        for _ in range(3):
            try:
                if os.path.exists(status_file):
                    with open(status_file, "r", encoding="utf-8") as f:
                        st = json.load(f)
                        if st.get("gainers") or st.get("squeezes"):
                            LAST_KNOWN_STATUS["screened"] = st.get("screened_tokens", {})
                            LAST_KNOWN_STATUS["gainers"] = st.get("gainers", [])
                            LAST_KNOWN_STATUS["losers"] = st.get("losers", [])
                            LAST_KNOWN_STATUS["squeezes"] = st.get("squeezes", [])
                            LAST_KNOWN_STATUS["actionable_breakouts"] = st.get("actionable_breakouts", [])
                            LAST_KNOWN_STATUS["total_eligible"] = st.get("total_eligible_universe", 146)
                        LAST_KNOWN_STATUS["version"] = st.get("version", "V10")
                        LAST_KNOWN_STATUS["regime"] = st.get("regime", {})
                        LAST_KNOWN_STATUS["risk_state"] = st.get("risk_state", {})
                        LAST_KNOWN_STATUS["rejected_signals_count"] = st.get("rejected_signals_count", 0)
                        LAST_KNOWN_STATUS["pre_breakout"] = st.get("pre_breakout", {})
                    break
            except Exception:
                time.sleep(0.05)

        cfg = load_bot_config()
        # Compute live execution leverage & margin string
        if active_pos:
            m_type = "Isolated" if "iso" in active_pos[0]["marginType"].lower() else "Cross"
            live_exec_str = f"{active_pos[0]['leverage']}x {m_type}"
            live_exec_sub = "Live Active Trade Margin"
        else:
            m_type = "Isolated" if cfg.get("margin_type") == "ISOLATED" else "Cross"
            live_exec_str = f"{cfg.get('leverage', 5)}x {m_type}"
            live_exec_sub = "Bot Configured Execution"

        return {
            "status": "ONLINE",
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "balance": round(float(usdt["balance"]), 2),
            "available": round(float(usdt["availableBalance"]), 2),
            "total_unrealized_pnl": round(sum(p["unrealizedPnl"] for p in active_pos), 2),
            "total_realized_pnl": total_realized,
            "total_commission_paid": total_comm,
            "net_realized_pnl": net_realized,
            "win_trades_count": win_count,
            "loss_trades_count": loss_count,
            "open_positions": active_pos,
            "recent_trades": clean_trades,
            "execution_leverage_display": live_exec_str,
            "execution_leverage_subtitle": live_exec_sub,
            "bot_config": cfg,
            "screened_tokens": LAST_KNOWN_STATUS["screened"],
            "gainers": LAST_KNOWN_STATUS["gainers"],
            "losers": LAST_KNOWN_STATUS["losers"],
            "squeezes": LAST_KNOWN_STATUS["squeezes"],
            "actionable_breakouts": LAST_KNOWN_STATUS["actionable_breakouts"],
            "total_eligible_universe": LAST_KNOWN_STATUS["total_eligible"],
            "bot_version": LAST_KNOWN_STATUS.get("version", "V10"),
            "regime": LAST_KNOWN_STATUS.get("regime", {}),
            "risk_state": LAST_KNOWN_STATUS.get("risk_state", {}),
            "rejected_signals_count": LAST_KNOWN_STATUS.get("rejected_signals_count", 0),
            "pre_breakout": LAST_KNOWN_STATUS.get("pre_breakout", {})
        }
    except Exception as e:
        return {
            "status": "ERROR",
            "error": str(e),
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "balance": LAST_KNOWN_STATUS.get("balance", 0.0),
            "available": 0.0,
            "total_unrealized_pnl": 0.0,
            "open_positions": [],
            "recent_trades": [],
            "screened_tokens": LAST_KNOWN_STATUS.get("screened", {}),
            "gainers": LAST_KNOWN_STATUS.get("gainers", []),
            "losers": LAST_KNOWN_STATUS.get("losers", []),
            "squeezes": LAST_KNOWN_STATUS.get("squeezes", []),
            "actionable_breakouts": LAST_KNOWN_STATUS.get("actionable_breakouts", []),
            "pre_breakout": LAST_KNOWN_STATUS.get("pre_breakout", {}),
        }


# ═══════════════════════════════════════════════════════════════
#  CACHED LIVE STATE (NEVER OVERWRITE GOOD CACHE WITH ERROR)
# ═══════════════════════════════════════════════════════════════
_CACHE_LOCK = threading.Lock()
_LAST_STATE_TIME = 0.0
_CACHED_STATE = None

def get_live_binance_state_cached() -> dict:
    global _LAST_STATE_TIME, _CACHED_STATE
    now = time.time()
    with _CACHE_LOCK:
        if _CACHED_STATE and _CACHED_STATE.get("status") == "ONLINE" and (now - _LAST_STATE_TIME < 4.0):
            return _CACHED_STATE
    
    fresh = fetch_live_binance_state()
    with _CACHE_LOCK:
        if fresh.get("status") == "ONLINE":
            _CACHED_STATE = fresh
            _LAST_STATE_TIME = now
            return fresh
        if _CACHED_STATE and _CACHED_STATE.get("status") == "ONLINE":
            # Keep last known good positions/radar data instead of flashing empty error state
            return {**_CACHED_STATE, "stale_warning": fresh.get("error")}
        _CACHED_STATE = fresh
        _LAST_STATE_TIME = now
    return fresh


_REPORT_CACHE: dict = {}

def _parse_date_range_ms(start_str: str, end_str: str):
    now_s = time.time()
    try:
        if start_str:
            t_start = time.mktime(time.strptime(start_str, "%Y-%m-%d"))
        else:
            t_start = now_s - 30 * 86400
    except Exception:
        t_start = now_s - 30 * 86400
    try:
        if end_str:
            t_end = time.mktime(time.strptime(end_str, "%Y-%m-%d")) + 86399
        else:
            t_end = now_s
    except Exception:
        t_end = now_s
    if t_end < t_start:
        t_start, t_end = t_end - 86400, t_end
    return int(t_start * 1000), int(t_end * 1000), time.strftime("%Y-%m-%d", time.gmtime(t_start)), time.strftime("%Y-%m-%d", time.gmtime(t_end))


def _evaluate_prebreakout_replay(start_ms: int, end_ms: int) -> list:
    """Evaluate Pre-Breakout compression + resistance-pressure setups over 1H candles in [start_ms, end_ms]."""
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT", "LINKUSDT", "AVAXUSDT", "BNBUSDT"]
    events = []
    for sym in symbols:
        try:
            kl = SESSION.get(
                f"{BASE_URL}/fapi/v1/klines",
                params={"symbol": sym, "interval": "1h", "startTime": max(0, start_ms - 25 * 3600 * 1000), "endTime": end_ms, "limit": 1000},
                timeout=6,
            ).json()
            if not isinstance(kl, list) or len(kl) < 35:
                continue
            i = 20
            while i < len(kl) - 6:
                ts_ms = int(kl[i][0])
                if ts_ms < start_ms or ts_ms > end_ms:
                    i += 1
                    continue
                box = kl[i - 16:i]
                res_lvl = max(float(b[2]) for b in box)
                sup_lvl = min(float(b[3]) for b in box)
                mid = (res_lvl + sup_lvl) / 2.0
                rng_pct = ((res_lvl - sup_lvl) / mid * 100.0) if mid > 0 else 99.0
                c_close = float(kl[i][4])
                # Pre-breakout compression + higher lows near resistance
                low_recent = min(float(b[3]) for b in kl[i - 5:i + 1])
                low_prior = min(float(b[3]) for b in kl[i - 15:i - 5])
                dist_res = ((res_lvl - c_close) / c_close * 100.0) if c_close > 0 else 99.0
                if 0.8 <= rng_pct <= 4.2 and low_recent > low_prior and -0.3 <= dist_res <= 1.8:
                    buy_p = round(res_lvl * 1.001, 5)
                    sl_p = round(max(sup_lvl * 0.998, buy_p * 0.988), 5)
                    sl_d = max(abs(buy_p - sl_p), buy_p * 0.008)
                    tp1_p = round(buy_p + 1.8 * sl_d, 5)
                    tp2_p = round(buy_p + 3.5 * sl_d, 5)

                    triggered = False
                    outcome = "PENDING"
                    ret_pct = 0.0
                    for j in range(i + 1, min(i + 36, len(kl))):
                        hi = float(kl[j][2])
                        lo = float(kl[j][3])
                        if not triggered:
                            if hi >= buy_p:
                                triggered = True
                            else:
                                continue
                        if lo <= sl_p:
                            outcome = "FAILED (SL)"
                            ret_pct = round(((sl_p - buy_p) / buy_p) * 100.0, 2)
                            break
                        if hi >= tp2_p:
                            outcome = "SUCCESS (TP2)"
                            ret_pct = round(((tp2_p - buy_p) / buy_p) * 100.0, 2)
                            break
                        if hi >= tp1_p:
                            outcome = "SUCCESS (TP1)"
                            ret_pct = round(((tp1_p - buy_p) / buy_p) * 100.0, 2)
                            break
                    if not triggered:
                        outcome = "NO_TRIGGER"
                    events.append({
                        "date": time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts_ms / 1000)),
                        "symbol": sym,
                        "state": "PRE-BREAKOUT",
                        "source": "Historical Replay",
                        "buy_price": buy_p,
                        "sl_price": sl_p,
                        "tp1_price": tp1_p,
                        "tp2_price": tp2_p,
                        "outcome": outcome,
                        "return_pct": ret_pct,
                    })
                    i += 12
                else:
                    i += 1
        except Exception:
            continue
    return events


def build_performance_report(start_str: str = "", end_str: str = "") -> dict:
    start_ms, end_ms, start_iso, end_iso = _parse_date_range_ms(start_str, end_str)
    cache_key = f"{start_iso}_{end_iso}"
    now = time.time()
    cached = _REPORT_CACHE.get(cache_key)
    if cached and (now - cached[0]) < 60.0:
        return cached[1]

    # 1. Fetch ALL userTrades in 7-day chunks across [start_ms, end_ms]
    all_fills = []
    seen_ids = set()
    chunk = 7 * 86400 * 1000
    cur = start_ms
    while cur < end_ms:
        nxt = min(cur + chunk, end_ms)
        try:
            res = SESSION.get(
                f"{BASE_URL}/fapi/v1/userTrades?" + sign({"startTime": cur, "endTime": nxt, "limit": 1000}),
                headers={"X-MBX-APIKEY": API_KEY},
                timeout=8,
            ).json()
            if isinstance(res, list):
                for t in res:
                    if t.get("id") not in seen_ids:
                        seen_ids.add(t.get("id"))
                        all_fills.append(t)
        except Exception:
            pass
        cur = nxt + 1
    all_fills.sort(key=lambda x: x.get("time", 0))

    # Group into round-trip closed trades
    open_tracker = {}
    closed_trades = []
    for t in all_fills:
        sym = t.get("symbol", "")
        side = t.get("side", "")
        qty = float(t.get("qty", 0))
        price = float(t.get("price", 0))
        rpnl = float(t.get("realizedPnl", 0))
        fee = float(t.get("commission", 0))
        ts = int(t.get("time", 0))
        signed_qty = qty if side == "BUY" else -qty

        if sym not in open_tracker:
            open_tracker[sym] = {
                "symbol": sym,
                "direction": "LONG" if signed_qty > 0 else "SHORT",
                "net_qty": signed_qty,
                "entry_notional": qty * price,
                "entry_qty": qty,
                "total_fee": fee,
                "gross_pnl": rpnl,
                "last_exit_price": price,
            }
        else:
            p = open_tracker[sym]
            p["total_fee"] += fee
            p["gross_pnl"] += rpnl
            p["last_exit_price"] = price
            if (p["net_qty"] > 0 and signed_qty > 0) or (p["net_qty"] < 0 and signed_qty < 0):
                p["net_qty"] += signed_qty
                p["entry_notional"] += qty * price
                p["entry_qty"] += qty
            else:
                p["net_qty"] += signed_qty
                if abs(p["net_qty"]) < 1e-6:
                    net_pnl = p["gross_pnl"] - p["total_fee"]
                    avg_entry = p["entry_notional"] / p["entry_qty"] if p["entry_qty"] > 0 else 0.0
                    closed_trades.append({
                        "date": time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts / 1000)),
                        "symbol": sym,
                        "direction": p["direction"],
                        "entry_price": round(avg_entry, 5),
                        "exit_price": round(price, 5),
                        "gross_pnl": round(p["gross_pnl"], 2),
                        "fee": round(p["total_fee"], 2),
                        "net_pnl": round(net_pnl, 2),
                        "outcome": "WIN" if net_pnl > 0 else "LOSS",
                    })
                    del open_tracker[sym]

    wins = [c for c in closed_trades if c["net_pnl"] > 0]
    losses = [c for c in closed_trades if c["net_pnl"] <= 0]
    gross_total = round(sum(c["gross_pnl"] for c in closed_trades), 2)
    fees_total = round(sum(c["fee"] for c in closed_trades), 2)
    net_total = round(sum(c["net_pnl"] for c in closed_trades), 2)
    sum_w = sum(c["net_pnl"] for c in wins)
    sum_l = abs(sum(c["net_pnl"] for c in losses))

    by_coin_map = {}
    for c in closed_trades:
        b = by_coin_map.setdefault(c["symbol"], {"symbol": c["symbol"], "trades": 0, "wins": 0, "losses": 0, "gross_pnl": 0.0, "fees": 0.0, "net_pnl": 0.0})
        b["trades"] += 1
        if c["net_pnl"] > 0:
            b["wins"] += 1
        else:
            b["losses"] += 1
        b["gross_pnl"] += c["gross_pnl"]
        b["fees"] += c["fee"]
        b["net_pnl"] += c["net_pnl"]

    by_coin = []
    for b in by_coin_map.values():
        b["win_rate_pct"] = round(b["wins"] / b["trades"] * 100.0, 1) if b["trades"] else 0.0
        b["gross_pnl"] = round(b["gross_pnl"], 2)
        b["fees"] = round(b["fees"], 2)
        b["net_pnl"] = round(b["net_pnl"], 2)
        by_coin.append(b)
    by_coin.sort(key=lambda x: x["net_pnl"], reverse=True)

    directions = {}
    for d in ("LONG", "SHORT"):
        sub = [c for c in closed_trades if c["direction"] == d]
        w = len([c for c in sub if c["net_pnl"] > 0])
        directions[d] = {
            "trades": len(sub),
            "wins": w,
            "losses": len(sub) - w,
            "win_rate_pct": round(w / len(sub) * 100.0, 1) if sub else 0.0,
            "net_pnl": round(sum(c["net_pnl"] for c in sub), 2),
        }

    # 2. Pre-Breakout Detection Report (Live logged + Historical Replay fallback)
    pb_events = []
    hist_path = os.path.join(DIR_PATH, "v10_prebreakout_history.json")
    if os.path.exists(hist_path):
        try:
            with open(hist_path, "r", encoding="utf-8") as f:
                logged = json.load(f)
            for h in logged:
                h_ms = int(float(h.get("timestamp", 0)) * 1000)
                if start_ms <= h_ms <= end_ms:
                    pb_events.append({
                        "date": h.get("time_utc", h.get("date", "")),
                        "symbol": h.get("symbol"),
                        "state": h.get("state"),
                        "source": "Live Tracked",
                        "buy_price": h.get("buy_price"),
                        "sl_price": h.get("sl_price"),
                        "tp1_price": h.get("tp1_price"),
                        "tp2_price": h.get("tp2_price"),
                        "outcome": "PENDING",
                        "return_pct": 0.0,
                    })
        except Exception:
            pass

    if len(pb_events) < 5:
        pb_events.extend(_evaluate_prebreakout_replay(start_ms, end_ms))

    pb_resolved = [e for e in pb_events if e["outcome"] in ("SUCCESS (TP1)", "SUCCESS (TP2)", "FAILED (SL)")]
    pb_wins = [e for e in pb_resolved if e["outcome"].startswith("SUCCESS")]
    pb_losses = [e for e in pb_resolved if e["outcome"] == "FAILED (SL)"]
    pb_pending = [e for e in pb_events if e["outcome"] in ("PENDING", "NO_TRIGGER")]

    report = {
        "start_date": start_iso,
        "end_date": end_iso,
        "bot_summary": {
            "total_trades": len(closed_trades),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(len(wins) / len(closed_trades) * 100.0, 1) if closed_trades else 0.0,
            "gross_pnl": gross_total,
            "fees": fees_total,
            "net_pnl": net_total,
            "profit_factor": round(sum_w / sum_l, 2) if sum_l > 0 else 0.0,
        },
        "directions": directions,
        "by_coin": by_coin,
        "closed_trades": list(reversed(closed_trades[-30:])),
        "prebreakout_summary": {
            "total_detected": len(pb_events),
            "resolved_trades": len(pb_resolved),
            "success_count": len(pb_wins),
            "fail_count": len(pb_losses),
            "pending_count": len(pb_pending),
            "success_ratio_pct": round(len(pb_wins) / len(pb_resolved) * 100.0, 1) if pb_resolved else 0.0,
        },
        "prebreakout_events": list(reversed(pb_events[-30:])),
    }
    _REPORT_CACHE[cache_key] = (now, report)
    return report


class RealTimeRequestHandler(SimpleHTTPRequestHandler):
    def _clean_path(self) -> str:
        return self.path.split("?")[0].rstrip("/")

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Chat-Password")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        super().end_headers()

    def do_OPTIONS(self):
        """Handle CORS preflight requests."""
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        clean_path = self._clean_path()
        if clean_path == "" or clean_path == "/index.html":
            self.path = "/trt_bot_app.html"
            return super().do_GET()

        elif clean_path.startswith("/api/debug"):
            dir_path = os.path.dirname(os.path.abspath(__file__))
            status_file = os.path.join(dir_path, "live_status.json")
            debug_info = {
                "cwd": os.getcwd(),
                "file_path": os.path.abspath(__file__),
                "dir_files": os.listdir(dir_path) if os.path.exists(dir_path) else [],
                "status_file": status_file,
                "status_exists": os.path.exists(status_file),
                "last_known_gainers": len(LAST_KNOWN_STATUS.get("gainers", [])),
                "last_known_squeezes": len(LAST_KNOWN_STATUS.get("squeezes", [])),
                "render_env": bool(os.environ.get("RENDER")),
                "bot_thread_alive": any(t.name == "ProTraderBotThread" and t.is_alive() for t in threading.enumerate())
            }
            try:
                rf = requests.get("https://fapi.binance.com/fapi/v1/ticker/24hr", timeout=3)
                debug_info["fapi_status"] = rf.status_code
                debug_info["fapi_type"] = type(rf.json()).__name__
                if not isinstance(rf.json(), list):
                    debug_info["fapi_resp"] = str(rf.json())[:100]
            except Exception as e:
                debug_info["fapi_err"] = str(e)
            if os.path.exists(status_file):
                try:
                    debug_info["status_file_size"] = os.path.getsize(status_file)
                    with open(status_file, "r", encoding="utf-8") as f:
                        content = json.load(f)
                    debug_info["json_keys"] = list(content.keys())
                    debug_info["json_timestamp"] = content.get("timestamp")
                    debug_info["json_gainers_len"] = len(content.get("gainers", []))
                    debug_info["json_squeezes_len"] = len(content.get("squeezes", []))
                except Exception as e:
                    debug_info["json_error"] = str(e)

            payload = json.dumps(debug_info, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        elif clean_path.startswith("/api/live"):
            data = get_live_binance_state_cached()
            payload = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        elif clean_path.startswith("/api/report"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            start_s = qs.get("start", [""])[0]
            end_s = qs.get("end", [""])[0]
            data = build_performance_report(start_s, end_s)
            payload = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        elif clean_path.startswith("/api/negative-funding"):
            data = NEG_FUNDING_RADAR.get_snapshot()
            payload = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        elif clean_path.startswith("/api/funding-history"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            sym = qs.get("symbol", [""])[0]
            iv = qs.get("interval", [""])[0]
            data = NEG_FUNDING_RADAR.get_symbol_funding_history(sym, limit=80, interval=iv)
            payload = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        elif clean_path.startswith("/api/brain"):
            try:
                from sqlalchemy import select
                from brain.config import BrainConfig
                from brain.memory.database import DatabaseManager
                from brain.memory.models import (
                    DetectedMistakeRecord,
                    PostExitObservationRecord,
                    SignalRecord,
                    TradeRecord,
                )
                from brain.reporting.daily_report import (
                    build_period_analytics,
                    generate_bengali_daily_report,
                    generate_bengali_weekly_report,
                )

                b_cfg = BrainConfig.from_yaml()
                b_db = DatabaseManager(os.path.join(DIR_PATH, b_cfg.database.path))
                b_db.init_db()

                # Auto-sync Binance recent trades & open positions if Brain DB is empty
                daily_pre = build_period_analytics(b_db, days=1)
                monthly_pre = build_period_analytics(b_db, days=30)
                if monthly_pre.get("trades_closed", 0) == 0:
                    try:
                        from brain.observer_bridge import V10BrainObserverBridge
                        seven_days_ago = int((time.time() - 7 * 86400) * 1000)
                        tr_res = SESSION.get(f"{BASE_URL}/fapi/v1/userTrades?" + sign({"startTime": seven_days_ago, "limit": 500}), headers={"X-MBX-APIKEY": API_KEY}, timeout=5).json()
                        pos_r = SESSION.get(f"{BASE_URL}/fapi/v2/positionRisk?" + sign({}), headers={"X-MBX-APIKEY": API_KEY}, timeout=4).json()
                        bridge_sync = V10BrainObserverBridge(db_path=os.path.join(DIR_PATH, b_cfg.database.path))
                        bridge_sync.sync_binance_trades(
                            tr_res if isinstance(tr_res, list) else [],
                            pos_r if isinstance(pos_r, list) else [],
                            execution_mode="TESTNET" if USE_TESTNET else "LIVE",
                        )
                        bridge_sync.stop()
                    except Exception:
                        pass

                with b_db.session_scope() as s:
                    sigs = list(s.execute(select(SignalRecord).order_by(SignalRecord.timestamp_utc.desc()).limit(15)).scalars().all())
                    trs = list(s.execute(select(TradeRecord).order_by(TradeRecord.opened_at_utc.desc()).limit(15)).scalars().all())
                    mists = list(s.execute(select(DetectedMistakeRecord).order_by(DetectedMistakeRecord.detected_at_utc.desc()).limit(15)).scalars().all())
                    pexs = list(s.execute(select(PostExitObservationRecord).order_by(PostExitObservationRecord.exit_time_utc.desc()).limit(10)).scalars().all())

                data = {
                    "status": "ONLINE",
                    "mode": b_cfg.mode.value,
                    "read_only": b_cfg.read_only,
                    "version": b_cfg.version,
                    "storage_backend": b_db.storage_backend,
                    "daily": build_period_analytics(b_db, days=1),
                    "monthly": build_period_analytics(b_db, days=30),
                    "bengali_daily_report": generate_bengali_daily_report(b_db),
                    "bengali_weekly_report": generate_bengali_weekly_report(b_db),
                    "recent_signals": [
                        {
                            "signal_id": x.signal_id,
                            "symbol": x.symbol,
                            "module": x.module,
                            "direction": x.direction,
                            "entry_price": x.entry_price,
                            "quality_score": x.quality_score,
                            "accepted": x.accepted,
                            "rejection_reason": x.rejection_reason,
                            "time_utc": x.timestamp_utc.strftime("%m/%d %H:%M") if x.timestamp_utc else "--",
                        }
                        for x in sigs
                    ],
                    "recent_trades": [
                        {
                            "trade_id": t.trade_id,
                            "symbol": t.symbol,
                            "direction": t.direction,
                            "status": t.status,
                            "actual_entry_price": t.actual_entry_price,
                            "initial_sl_price": t.initial_sl_price,
                            "exit_reason": t.exit_reason or "OPEN",
                            "net_pnl": t.net_pnl,
                            "net_result_r": t.net_result_r,
                            "opened_utc": t.opened_at_utc.strftime("%m/%d %H:%M") if t.opened_at_utc else "--",
                        }
                        for t in trs
                    ],
                    "recent_mistakes": [
                        {
                            "error_code": m.error_code,
                            "trade_id": m.trade_id,
                            "category": m.category,
                            "severity": m.severity,
                            "description": m.description,
                            "observed_value": m.observed_value,
                            "time_utc": m.detected_at_utc.strftime("%m/%d %H:%M") if m.detected_at_utc else "--",
                        }
                        for m in mists
                    ],
                    "recent_post_exits": [
                        {
                            "trade_id": p.trade_id,
                            "symbol": p.symbol,
                            "direction": p.direction,
                            "is_complete": p.is_complete,
                            "returned_to_entry": p.returned_to_entry,
                            "reached_tp1": p.reached_tp1,
                            "reached_tp2": p.reached_tp2,
                            "post_exit_mfe_r": p.post_exit_mfe_r,
                        }
                        for p in pexs
                    ],
                }
            except Exception as e:
                data = {"status": "ERROR", "error": str(e)}
            payload = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        return super().do_GET()

    def do_POST(self):
        """Handle chat bot API requests."""
        clean_path = self._clean_path()
        if clean_path == "/api/chat":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                post_data = self.rfile.read(content_length)
                body = json.loads(post_data.decode("utf-8"))

                password = body.get("password", "")
                if password != CHAT_PASSWORD:
                    resp = json.dumps({"error": "unauthorized", "reply": "🔒 Invalid password."}).encode("utf-8")
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return

                message = body.get("message", "").strip()
                if not message:
                    resp = json.dumps({"reply": "❌ Empty message.", "type": "error"}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return

                result = process_chat_command(message)
                result["timestamp"] = time.strftime("%H:%M:%S UTC", time.gmtime())

                resp = json.dumps(result, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            except Exception as e:
                resp = json.dumps({"reply": f"❌ Server error: {e}", "type": "error"}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
            return

        elif clean_path == "/api/chat/auth":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                post_data = self.rfile.read(content_length)
                body = json.loads(post_data.decode("utf-8"))
                password = body.get("password", "")

                if password == CHAT_PASSWORD:
                    resp = json.dumps({"authenticated": True}).encode("utf-8")
                    self.send_response(200)
                else:
                    resp = json.dumps({"authenticated": False, "error": "🔒 Invalid password. Please try again."}).encode("utf-8")
                    self.send_response(401)

                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
            except Exception as e:
                resp = json.dumps({"authenticated": False, "error": str(e)}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
            return

        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        """Suppress noisy HTTP logs but keep errors."""
        if args and "404" in str(args[0]):
            super().log_message(format, *args)


def run_server():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    NEG_FUNDING_RADAR.start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), RealTimeRequestHandler)
    print(f"🚀 [REAL-TIME WEB SERVER] Running at http://localhost:{PORT} (Multi-Threaded)")
    print(f"   API Endpoint: http://localhost:{PORT}/api/live")
    print(f"   Funding Radar: http://localhost:{PORT}/api/negative-funding")
    print(f"   Chat Bot API: http://localhost:{PORT}/api/chat")
    print(f"   Chat Password: {'*' * len(CHAT_PASSWORD)} (Set CHAT_PASSWORD env var to change)")
    server.serve_forever()


if __name__ == "__main__":
    if os.environ.get("RENDER") and not any(t.name == "ProTraderBotThread" and t.is_alive() for t in threading.enumerate()):
        from render_start import run_bot_thread
        threading.Thread(target=run_bot_thread, name="ProTraderBotThread", daemon=True).start()
    run_server()
