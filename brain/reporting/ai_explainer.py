"""Step 19 — Read-only Natural Language AI Explainer (uses verified SQLite analytics only)."""
from collections import Counter
from typing import Any, Dict
from sqlalchemy import select

from brain.memory.database import DatabaseManager
from brain.memory.models import DetectedMistakeRecord, PostExitObservationRecord, TradeRecord
from brain.reporting.daily_report import build_period_analytics


class BrainExplainer:
    """Answers trading questions in Bengali/English strictly from verified Brain DB analytics."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def answer(self, question: str, days: int = 30) -> Dict[str, Any]:
        q = question.lower()
        summary = build_period_analytics(self.db, days=days)

        with self.db.session_scope() as s:
            mistakes = list(s.execute(select(DetectedMistakeRecord)).scalars().all())
            post_exits = list(s.execute(select(PostExitObservationRecord)).scalars().all())
            trades = list(s.execute(select(TradeRecord)).scalars().all())

        err_counts = Counter(m.error_code for m in mistakes if m.error_code != "NONE")
        top_errors = err_counts.most_common(5)
        recovered_tp1 = sum(1 for p in post_exits if p.reached_tp1)

        if "recover" in q or "tp" in q or "sl" in q or "রিকভার" in q:
            ans = (
                f"গত {days} দিনে রেকর্ডকৃত {len(post_exits)}টি এক্সিটের মধ্যে "
                f"{recovered_tp1}টি ট্রেড এক্সিটের পর আসল TP1 লেভেলে পৌঁছেছে "
                f"(হাইপোথিসিস: NOT_VALIDATED — স্ট্রাকচারাল SL ও এন্ট্রি টাইমিং রিসার্চযোগ্য)।"
            )
        elif "mistake" in q or "ভুল" in q or "error" in q:
            ans = (
                f"গত {days} দিনে কনফার্মড ভুল: {summary['confirmed_errors_count']}টি। "
                f"সবচেয়ে বেশি শনাক্ত কোড: {top_errors if top_errors else 'কোনো ভুল পাওয়া যায়নি'}।"
            )
        else:
            ans = (
                f"গত {days} দিনের সারাংশ ({summary['from_utc']} → {summary['to_utc']}): "
                f"মোট ট্রেড {len(trades)}টি (Closed: {summary['trades_closed']}, "
                f"Win Rate: {summary['win_rate_pct']}%, Net PnL: {summary['net_pnl_usdt']:+.2f} USDT)।"
            )

        return {
            "question": question,
            "answer": ans,
            "sample_size": len(trades),
            "period_days": days,
            "read_only": True,
            "facts": summary,
            "top_error_codes": top_errors,
        }
