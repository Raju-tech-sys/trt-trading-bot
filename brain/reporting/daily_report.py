"""Step 19 — Verified Bengali & English Daily/Weekly Trading Intelligence Reports."""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict
from sqlalchemy import select

from brain.memory.database import DatabaseManager
from brain.memory.models import (
    DetectedMistakeRecord,
    PostExitObservationRecord,
    SignalRecord,
    TradeRecord,
)


def build_period_analytics(db: DatabaseManager, days: int = 1) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)

    with db.session_scope() as s:
        signals = list(s.execute(select(SignalRecord).where(SignalRecord.timestamp_utc >= since)).scalars().all())
        trades = list(s.execute(select(TradeRecord).where(TradeRecord.opened_at_utc >= since)).scalars().all())
        mistakes = list(s.execute(select(DetectedMistakeRecord).where(DetectedMistakeRecord.detected_at_utc >= since)).scalars().all())
        post_exits = list(s.execute(select(PostExitObservationRecord).where(PostExitObservationRecord.exit_time_utc >= since)).scalars().all())

    closed = [t for t in trades if t.status == "CLOSED"]
    wins = [t for t in closed if (t.net_pnl or 0.0) > 0]
    losses = [t for t in closed if (t.net_pnl or 0.0) < 0]
    net_pnl = sum(float(t.net_pnl or 0.0) for t in closed)
    win_rate = (len(wins) / len(closed) * 100.0) if closed else 0.0

    confirmed_errors = [m for m in mistakes if m.category == "CONFIRMED_ERROR"]
    sl_recovered_tp1 = sum(1 for p in post_exits if p.reached_tp1)

    return {
        "period_days": days,
        "from_utc": since.strftime("%Y-%m-%d %H:%M UTC"),
        "to_utc": now.strftime("%Y-%m-%d %H:%M UTC"),
        "signals_total": len(signals),
        "signals_accepted": sum(1 for sg in signals if sg.accepted),
        "signals_rejected": sum(1 for sg in signals if not sg.accepted),
        "trades_open": sum(1 for t in trades if t.status == "OPEN"),
        "trades_closed": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(win_rate, 1),
        "net_pnl_usdt": round(net_pnl, 2),
        "confirmed_errors_count": len(confirmed_errors),
        "post_exit_watched": len(post_exits),
        "post_exit_recovered_tp1": sl_recovered_tp1,
    }


def generate_bengali_daily_report(db: DatabaseManager) -> str:
    a = build_period_analytics(db, days=1)
    return (
        f"🧠 T.R Technology AI Brain — দৈনিক রিপোর্ট ({a['to_utc']})\n"
        f"• মোট সিগন্যাল: {a['signals_total']} (Accepted: {a['signals_accepted']} | Rejected: {a['signals_rejected']})\n"
        f"• ক্লোজড ট্রেড: {a['trades_closed']} (Win: {a['wins']} | Loss: {a['losses']} | Win Rate: {a['win_rate_pct']}%)\n"
        f"• নেট PnL: {a['net_pnl_usdt']:+.2f} USDT\n"
        f"• কনফার্মড ভুল (Rule Violation): {a['confirmed_errors_count']}টি\n"
        f"• এক্সিটের পর TP1 রিকভারি: {a['post_exit_recovered_tp1']} / {a['post_exit_watched']}টি"
    )


def generate_bengali_weekly_report(db: DatabaseManager) -> str:
    a = build_period_analytics(db, days=7)
    return (
        f"📊 T.R Technology AI Brain — সাপ্তাহিক রিপোর্ট (গত ৭ দিন)\n"
        f"• সময়কাল: {a['from_utc']} → {a['to_utc']}\n"
        f"• মোট সিগন্যাল: {a['signals_total']} (Accepted: {a['signals_accepted']} | Rejected: {a['signals_rejected']})\n"
        f"• ক্লোজড ট্রেড: {a['trades_closed']} (Win: {a['wins']} | Loss: {a['losses']} | Win Rate: {a['win_rate_pct']}%)\n"
        f"• সাপ্তাহিক নেট PnL: {a['net_pnl_usdt']:+.2f} USDT\n"
        f"• কনফার্মড ভুল: {a['confirmed_errors_count']}টি | Post-Exit TP1 রিকভারি: {a['post_exit_recovered_tp1']}টি"
    )
