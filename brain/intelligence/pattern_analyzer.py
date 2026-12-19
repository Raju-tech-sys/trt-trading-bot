"""Step 12 — Statistical Pattern Recognition & Cohort Analyzer."""
from dataclasses import asdict, dataclass
import math
from statistics import median
from typing import Any, Dict, List, Optional


@dataclass
class CohortStats:
    group_by: str
    group_value: str
    trades_count: int
    status: str  # OK | INSUFFICIENT_DATA
    win_rate_pct: float
    avg_win_r: float
    avg_loss_r: float
    net_expectancy_r: float
    profit_factor: float
    median_mfe_r: Optional[float]
    median_mae_r: Optional[float]
    tp1_hit_rate_pct: float
    tp2_hit_rate_pct: float
    initial_sl_rate_pct: float
    post_sl_recovery_rate_pct: Optional[float]
    win_rate_ci95_low: float
    win_rate_ci95_high: float
    stability_diff_r: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _wilson_ci(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = wins / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return round(max(0.0, (center - half) * 100.0), 2), round(min(100.0, (center + half) * 100.0), 2)


class PatternAnalyzer:
    """Computes statistical cohort metrics & ranked research hypotheses (never alters rules)."""

    def __init__(self, min_sample_size: int = 10):
        self.min_sample_size = min_sample_size

    def analyze_group(self, group_by: str, group_value: str, records: List[Dict[str, Any]]) -> CohortStats:
        n = len(records)
        if n == 0:
            return CohortStats(
                group_by=group_by,
                group_value=group_value,
                trades_count=0,
                status="INSUFFICIENT_DATA",
                win_rate_pct=0.0,
                avg_win_r=0.0,
                avg_loss_r=0.0,
                net_expectancy_r=0.0,
                profit_factor=0.0,
                median_mfe_r=None,
                median_mae_r=None,
                tp1_hit_rate_pct=0.0,
                tp2_hit_rate_pct=0.0,
                initial_sl_rate_pct=0.0,
                post_sl_recovery_rate_pct=None,
                win_rate_ci95_low=0.0,
                win_rate_ci95_high=0.0,
                stability_diff_r=None,
            )

        r_vals = [float(r.get("net_result_r") or 0.0) for r in records]
        wins = [r for r in r_vals if r > 0]
        losses = [r for r in r_vals if r < 0]

        win_rate = (len(wins) / n) * 100.0
        avg_win_r = (sum(wins) / len(wins)) if wins else 0.0
        avg_loss_r = (sum(losses) / len(losses)) if losses else 0.0
        expectancy = sum(r_vals) / n
        gross_win = sum(wins)
        gross_loss = abs(sum(losses))
        pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

        mfes = [float(r["mfe_r"]) for r in records if r.get("mfe_r") is not None]
        maes = [float(r["mae_r"]) for r in records if r.get("mae_r") is not None]

        tp1_hits = sum(1 for r in records if r.get("tp1_hit"))
        tp2_hits = sum(1 for r in records if r.get("tp2_hit"))
        init_sl = sum(1 for r in records if r.get("exit_reason") == "INITIAL_SL")

        sl_records = [r for r in records if r.get("exit_reason") == "INITIAL_SL" and r.get("post_sl_recovered_tp1") is not None]
        post_sl_rec = (
            round(sum(1 for r in sl_records if r["post_sl_recovered_tp1"]) / len(sl_records) * 100.0, 2)
            if sl_records
            else None
        )

        ci_low, ci_high = _wilson_ci(len(wins), n)

        # Temporal stability: compare first half vs second half expectancy
        stability_diff = None
        if n >= 6:
            mid = n // 2
            e1 = sum(r_vals[:mid]) / mid
            e2 = sum(r_vals[mid:]) / (n - mid)
            stability_diff = round(abs(e1 - e2), 3)

        status = "OK" if n >= self.min_sample_size else "INSUFFICIENT_DATA"

        return CohortStats(
            group_by=group_by,
            group_value=str(group_value),
            trades_count=n,
            status=status,
            win_rate_pct=round(win_rate, 2),
            avg_win_r=round(avg_win_r, 3),
            avg_loss_r=round(avg_loss_r, 3),
            net_expectancy_r=round(expectancy, 3),
            profit_factor=round(pf, 2),
            median_mfe_r=round(median(mfes), 3) if mfes else None,
            median_mae_r=round(median(maes), 3) if maes else None,
            tp1_hit_rate_pct=round(tp1_hits / n * 100.0, 2),
            tp2_hit_rate_pct=round(tp2_hits / n * 100.0, 2),
            initial_sl_rate_pct=round(init_sl / n * 100.0, 2),
            post_sl_recovery_rate_pct=post_sl_rec,
            win_rate_ci95_low=ci_low,
            win_rate_ci95_high=ci_high,
            stability_diff_r=stability_diff,
        )

    def analyze_cohorts(self, records: List[Dict[str, Any]], group_fields: Optional[List[str]] = None) -> Dict[str, List[CohortStats]]:
        fields = group_fields or ["symbol", "module", "direction", "regime", "exit_reason"]
        results: Dict[str, List[CohortStats]] = {}
        for fld in fields:
            buckets: Dict[str, List[Dict[str, Any]]] = {}
            for r in records:
                val = str(r.get(fld) or "UNKNOWN")
                buckets.setdefault(val, []).append(r)
            stats_list = [self.analyze_group(fld, k, v) for k, v in buckets.items()]
            stats_list.sort(key=lambda s: s.net_expectancy_r)
            results[fld] = stats_list
        return results

    def generate_hypotheses(self, cohort_results: Dict[str, List[CohortStats]]) -> List[Dict[str, Any]]:
        """Rank negative-expectancy cohorts with sufficient samples as research hypotheses."""
        hypotheses: List[Dict[str, Any]] = []
        for fld, groups in cohort_results.items():
            for g in groups:
                if g.status == "OK" and g.net_expectancy_r < 0:
                    hypotheses.append({
                        "group_by": fld,
                        "group_value": g.group_value,
                        "trades_count": g.trades_count,
                        "net_expectancy_r": g.net_expectancy_r,
                        "win_rate_pct": g.win_rate_pct,
                        "post_sl_recovery_rate_pct": g.post_sl_recovery_rate_pct,
                        "hypothesis": f"{fld}={g.group_value} shows negative expectancy ({g.net_expectancy_r:+.2f}R over {g.trades_count} trades).",
                        "status": "NOT_VALIDATED",
                    })
        hypotheses.sort(key=lambda h: h["net_expectancy_r"])
        return hypotheses
