"""Step 16 — AI Decision Engine (OBSERVER | ANALYST | ADVISOR | FILTER)."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from brain.config import BrainMode
from brain.intelligence.feature_engine import FEATURE_NAMES


@dataclass
class DecisionResult:
    signal_id: str
    mode: str
    action: str  # OBSERVE_ONLY | RECOMMEND_ACCEPT | RECOMMEND_REJECT | ALLOW | BLOCK
    decision_applied: bool
    reason: str
    estimated_profit_prob: Optional[float] = None
    estimated_return_r: Optional[float] = None
    model_version: Optional[str] = None
    timestamp_utc: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AIDecisionEngine:
    """
    Evaluates existing strategy signals only; never creates orders or touches SL/TP/risk.
    FILTER mode requires explicit human_approved=True and validated=True.
    """

    def __init__(
        self,
        mode: BrainMode = BrainMode.OBSERVER,
        min_prob_threshold: float = 0.52,
        min_expected_r: float = 0.05,
        max_missing_features: int = 4,
        human_approved_filter: bool = False,
        validated_filter: bool = False,
    ):
        self.mode = mode
        self.min_prob_threshold = min_prob_threshold
        self.min_expected_r = min_expected_r
        self.max_missing_features = max_missing_features
        self.human_approved_filter = human_approved_filter
        self.validated_filter = validated_filter

    def evaluate(
        self,
        signal_id: str,
        features: Dict[str, Optional[float]],
        prediction: Optional[Dict[str, Any]] = None,
        model_healthy: bool = True,
        prediction_age_sec: float = 0.0,
        max_prediction_age_sec: float = 30.0,
    ) -> DecisionResult:
        now_iso = datetime.now(timezone.utc).isoformat()

        if self.mode in (BrainMode.OBSERVER, BrainMode.ANALYST):
            return DecisionResult(
                signal_id=signal_id,
                mode=self.mode.value,
                action="OBSERVE_ONLY",
                decision_applied=False,
                reason=f"{self.mode.value} mode never filters live strategy signals.",
                timestamp_utc=now_iso,
            )

        # Schema & completeness check
        missing_cnt = sum(1 for k in FEATURE_NAMES if features.get(k) is None)
        if missing_cnt > self.max_missing_features:
            is_filter = self.mode == BrainMode.FILTER and self.human_approved_filter and self.validated_filter
            return DecisionResult(
                signal_id=signal_id,
                mode=self.mode.value,
                action="BLOCK" if is_filter else "RECOMMEND_REJECT",
                decision_applied=is_filter,
                reason=f"INCOMPLETE_FEATURES ({missing_cnt} missing > {self.max_missing_features})",
                timestamp_utc=now_iso,
            )

        # Model health & stale prediction check
        if not model_healthy or prediction is None or prediction_age_sec > max_prediction_age_sec:
            is_filter = self.mode == BrainMode.FILTER and self.human_approved_filter and self.validated_filter
            return DecisionResult(
                signal_id=signal_id,
                mode=self.mode.value,
                action="BLOCK" if is_filter else "OBSERVE_ONLY",
                decision_applied=is_filter,
                reason="SAFE_FALLBACK_MODEL_UNHEALTHY_OR_STALE",
                timestamp_utc=now_iso,
            )

        prob = float(prediction.get("estimated_profit_probability", 0.0))
        exp_r = float(prediction.get("estimated_return_r", 0.0))
        model_ver = prediction.get("model_version")

        passes = (prob >= self.min_prob_threshold) and (exp_r >= self.min_expected_r)

        if self.mode == BrainMode.ADVISOR:
            return DecisionResult(
                signal_id=signal_id,
                mode=self.mode.value,
                action="RECOMMEND_ACCEPT" if passes else "RECOMMEND_REJECT",
                decision_applied=False,
                reason=f"ADVISOR_EVAL (prob={prob:.2f}, exp_r={exp_r:+.2f})",
                estimated_profit_prob=prob,
                estimated_return_r=exp_r,
                model_version=model_ver,
                timestamp_utc=now_iso,
            )

        # FILTER mode: strictly gated by human approval & independent validation
        if not (self.human_approved_filter and self.validated_filter):
            return DecisionResult(
                signal_id=signal_id,
                mode=self.mode.value,
                action="OBSERVE_ONLY",
                decision_applied=False,
                reason="FILTER_MODE_REQUIRES_VALIDATION_AND_HUMAN_APPROVAL",
                estimated_profit_prob=prob,
                estimated_return_r=exp_r,
                model_version=model_ver,
                timestamp_utc=now_iso,
            )

        return DecisionResult(
            signal_id=signal_id,
            mode=self.mode.value,
            action="ALLOW" if passes else "BLOCK",
            decision_applied=True,
            reason=f"FILTER_APPLIED (prob={prob:.2f}, exp_r={exp_r:+.2f})",
            estimated_profit_prob=prob,
            estimated_return_r=exp_r,
            model_version=model_ver,
            timestamp_utc=now_iso,
        )
