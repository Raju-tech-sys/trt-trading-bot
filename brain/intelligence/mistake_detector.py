"""Step 11 — Configurable Automatic Mistake Detection Engine (ERR-001..ERR-025)."""
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid

from brain.events import BrainEventType, ExitReason
from brain.memory.repository import BrainRepository


DETECTION_VERSION = "v1.0.0"


class FindingCategory(str, Enum):
    CONFIRMED_ERROR = "CONFIRMED_ERROR"
    OBSERVATION = "OBSERVATION"
    RESEARCH_HYPOTHESIS = "RESEARCH_HYPOTHESIS"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    NO_DETECTED_ERROR = "NO_DETECTED_ERROR"


@dataclass
class MistakeFinding:
    error_code: str
    trade_id: str
    category: FindingCategory
    severity: str  # HIGH|MEDIUM|LOW|INFO
    description: str
    observed_value: str
    expected_value: str
    supporting_evidence: Dict[str, Any] = field(default_factory=dict)
    suggested_research: str = ""
    detection_version: str = DETECTION_VERSION
    is_finalized: bool = False
    finding_id: str = field(default_factory=lambda: f"FND-{uuid.uuid4().hex[:12]}")

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["category"] = self.category.value
        return d


class MistakeDetectionEngine:
    """
    Separates confirmed rule violations from normal trading losses and
    post-exit research hypotheses (Loss != Mistake, Profit != Correct Decision).
    """

    def __init__(
        self,
        repo: Optional[BrainRepository] = None,
        max_slippage_pct: float = 0.25,
        max_cost_r_ratio: float = 0.20,
        min_candle_body_ratio: float = 0.30,
        min_available_rr: float = 1.20,
    ):
        self.repo = repo
        self.max_slippage_pct = max_slippage_pct
        self.max_cost_r_ratio = max_cost_r_ratio
        self.min_candle_body_ratio = min_candle_body_ratio
        self.min_available_rr = min_available_rr

    def analyze(
        self,
        trade: Dict[str, Any],
        events: List[Dict[str, Any]],
        fills: List[Dict[str, Any]],
        snapshot: Optional[Dict[str, Any]] = None,
        features: Optional[Dict[str, Optional[float]]] = None,
        excursion: Optional[Dict[str, Any]] = None,
        post_exit: Optional[Dict[str, Any]] = None,
    ) -> List[MistakeFinding]:
        trade_id = str(trade.get("trade_id", ""))
        direction = str(trade.get("direction", "LONG")).upper()
        exit_reason = str(trade.get("exit_reason") or ExitReason.UNKNOWN.value)
        findings: List[MistakeFinding] = []

        # ─── CONFIRMED ERRORS (Rule / Execution Violations) ───
        sl_created = any(e.get("event_type") == BrainEventType.SL_ORDER_CREATED.value for e in events)
        sl_failed = any(e.get("event_type") == BrainEventType.SL_ORDER_FAILED.value for e in events)
        if sl_failed or (events and not sl_created):
            findings.append(MistakeFinding(
                error_code="ERR-006",
                trade_id=trade_id,
                category=FindingCategory.CONFIRMED_ERROR,
                severity="HIGH",
                description="Missing or failed protective Stop-Loss order.",
                observed_value="SL_FAILED" if sl_failed else "NO_SL_CREATED",
                expected_value="SL_ORDER_CREATED",
                suggested_research="Audit SL placement & retry atomicity in execute_trade / manage_active_positions.",
            ))

        be_activated = any(e.get("event_type") == BrainEventType.BREAKEVEN_ACTIVATED.value for e in events)
        tp1_filled = any(f.get("fill_role") == "TP1" for f in fills)
        if be_activated and not tp1_filled:
            findings.append(MistakeFinding(
                error_code="ERR-004",
                trade_id=trade_id,
                category=FindingCategory.CONFIRMED_ERROR,
                severity="MEDIUM",
                description="Breakeven SL activated before TP1 was filled.",
                observed_value="BE_BEFORE_TP1",
                expected_value="BE_AFTER_TP1_FILL",
                suggested_research="Test delaying BE until TP1 (1.8R) vs current +0.80% rule.",
            ))

        # ERR-011: Unknown exit reason -> Investigation
        if exit_reason == ExitReason.UNKNOWN.value:
            findings.append(MistakeFinding(
                error_code="ERR-011",
                trade_id=trade_id,
                category=FindingCategory.OBSERVATION,
                severity="HIGH",
                description="Trade closed with UNKNOWN exit reason.",
                observed_value="UNKNOWN",
                expected_value="Explicit ExitReason code",
                suggested_research="Reconcile exchange order history & AlgoOrder triggers.",
            ))

        # ─── OBSERVATIONS (Execution / Market Context) ───
        expected_entry = float(trade.get("expected_entry_price") or trade.get("actual_entry_price") or 0.0)
        actual_entry = float(trade.get("actual_entry_price") or expected_entry)
        if expected_entry > 0:
            raw_slip = (actual_entry - expected_entry) / expected_entry * 100.0
            slip = raw_slip if direction == "LONG" else -raw_slip
            if slip > self.max_slippage_pct:
                findings.append(MistakeFinding(
                    error_code="ERR-012",
                    trade_id=trade_id,
                    category=FindingCategory.OBSERVATION,
                    severity="MEDIUM",
                    description="Excessive adverse entry slippage.",
                    observed_value=f"{slip:+.3f}%",
                    expected_value=f"<= {self.max_slippage_pct:.2f}%",
                    suggested_research="Evaluate limit/maker entry or spread filter tightening.",
                ))

        if features:
            body_ratio = features.get("candle_body_ratio")
            if body_ratio is not None and body_ratio < self.min_candle_body_ratio:
                findings.append(MistakeFinding(
                    error_code="ERR-013",
                    trade_id=trade_id,
                    category=FindingCategory.OBSERVATION,
                    severity="LOW",
                    description="Weak confirmation candle body ratio at entry.",
                    observed_value=f"{body_ratio:.2f}",
                    expected_value=f">= {self.min_candle_body_ratio:.2f}",
                    suggested_research="Test filtering entries with candle_body_ratio < 0.30.",
                ))

            btc_align = features.get("btc_alignment")
            if btc_align is not None and btc_align < 0:
                findings.append(MistakeFinding(
                    error_code="ERR-014",
                    trade_id=trade_id,
                    category=FindingCategory.OBSERVATION,
                    severity="MEDIUM",
                    description="Trade entered opposite to BTC 1H trend.",
                    observed_value="OPPOSITE_BTC",
                    expected_value="ALIGNED_OR_NEUTRAL",
                    suggested_research="Compare expectancy when btc_alignment == -1 vs >= 0.",
                ))

            avail_rr = features.get("available_rr")
            if avail_rr is not None and avail_rr < self.min_available_rr:
                findings.append(MistakeFinding(
                    error_code="ERR-022",
                    trade_id=trade_id,
                    category=FindingCategory.OBSERVATION,
                    severity="MEDIUM",
                    description="Insufficient available reward-to-risk ratio.",
                    observed_value=f"{avail_rr:.2f}R",
                    expected_value=f">= {self.min_available_rr:.2f}R",
                    suggested_research="Check TP1 distance relative to initial SL.",
                ))

            cost_r = features.get("trading_cost_r")
            if cost_r is not None and cost_r > self.max_cost_r_ratio:
                findings.append(MistakeFinding(
                    error_code="ERR-025",
                    trade_id=trade_id,
                    category=FindingCategory.OBSERVATION,
                    severity="MEDIUM",
                    description="Excessive transaction cost relative to 1R risk.",
                    observed_value=f"{cost_r:.2f}R",
                    expected_value=f"<= {self.max_cost_r_ratio:.2f}R",
                    suggested_research="Widen minimum SL % or use limit maker entries.",
                ))

        # ─── RESEARCH HYPOTHESES (Finalized after Post-Exit Window) ───
        is_finalized = bool(post_exit and post_exit.get("is_complete"))
        if post_exit and exit_reason in (ExitReason.INITIAL_SL.value, ExitReason.BREAKEVEN_SL.value):
            if post_exit.get("reached_tp1"):
                findings.append(MistakeFinding(
                    error_code="ERR-018" if exit_reason == ExitReason.INITIAL_SL.value else "ERR-020",
                    trade_id=trade_id,
                    category=FindingCategory.RESEARCH_HYPOTHESIS,
                    severity="INFO",
                    description=(
                        "Price recovered to original TP1 after stop-out (hypothesis only; not proof of error)."
                    ),
                    observed_value="POST_EXIT_TP1_REACHED",
                    expected_value="Sustained adverse move or TP1 reached in-trade",
                    supporting_evidence={
                        "returned_to_entry": post_exit.get("returned_to_entry"),
                        "reached_tp1": post_exit.get("reached_tp1"),
                        "reached_tp2": post_exit.get("reached_tp2"),
                        "mfe_r": excursion.get("mfe_r") if excursion else None,
                    },
                    suggested_research="Test structural stop placement & entry pullback confirmation.",
                    is_finalized=is_finalized,
                ))

        if not findings:
            findings.append(MistakeFinding(
                error_code="NONE",
                trade_id=trade_id,
                category=FindingCategory.NO_DETECTED_ERROR,
                severity="INFO",
                description="No rule violations or anomalies detected.",
                observed_value="OK",
                expected_value="OK",
                is_finalized=is_finalized,
            ))

        if self.repo is not None:
            for f in findings:
                self.repo.save_detected_mistake({
                    "finding_id": f.finding_id,
                    "trade_id": f.trade_id,
                    "error_code": f.error_code,
                    "category": f.category.value,
                    "severity": f.severity,
                    "description": f.description,
                    "observed_value": f.observed_value,
                    "expected_value": f.expected_value,
                    "supporting_evidence_json": f.supporting_evidence,
                    "suggested_research": f.suggested_research,
                    "detection_version": f.detection_version,
                    "is_finalized": f.is_finalized,
                })

        return findings
