"""Typed configuration loader for T.R Technology AI Brain."""
from dataclasses import dataclass, field
from enum import Enum
import os
from typing import Any, Dict
import yaml


class BrainMode(str, Enum):
    OBSERVER = "OBSERVER"
    ANALYST = "ANALYST"
    ADVISOR = "ADVISOR"
    FILTER = "FILTER"


@dataclass(frozen=True)
class DatabaseConfig:
    engine: str = "sqlite"
    path: str = "database/tr_brain.db"
    save_all_signals: bool = True
    save_rejected_signals: bool = True
    save_order_events: bool = True


@dataclass(frozen=True)
class IntelligenceConfig:
    market_snapshot: bool = True
    feature_engineering: bool = True
    trade_autopsy: bool = True
    mistake_detection: bool = True
    mfe_mae_tracking: bool = True
    post_exit_tracking: bool = True
    post_exit_minutes: int = 180
    pattern_analysis: bool = True


@dataclass(frozen=True)
class MachineLearningConfig:
    enabled: bool = False
    training_enabled: bool = False
    prediction_enabled: bool = False
    baseline: str = "logistic_regression"
    candidate: str = "xgboost"
    live_filtering: bool = False


@dataclass(frozen=True)
class SafetyConfig:
    direct_exchange_access: bool = False
    can_open_position: bool = False
    can_close_position: bool = False
    can_modify_stop_loss: bool = False
    can_modify_take_profit: bool = False
    can_increase_leverage: bool = False
    can_increase_risk: bool = False
    can_override_risk_engine: bool = False

    def validate(self) -> None:
        """Enforce hard safety invariants: AI Brain never touches orders or risk."""
        forbidden = [
            ("direct_exchange_access", self.direct_exchange_access),
            ("can_open_position", self.can_open_position),
            ("can_close_position", self.can_close_position),
            ("can_modify_stop_loss", self.can_modify_stop_loss),
            ("can_modify_take_profit", self.can_modify_take_profit),
            ("can_increase_leverage", self.can_increase_leverage),
            ("can_increase_risk", self.can_increase_risk),
            ("can_override_risk_engine", self.can_override_risk_engine),
        ]
        violations = [name for name, val in forbidden if val]
        if violations:
            raise ValueError(f"Unsafe AI Brain safety flags enabled: {', '.join(violations)}")


@dataclass(frozen=True)
class BrainConfig:
    name: str = "T.R Technology AI Brain"
    version: str = "1.0.0"
    enabled: bool = True
    mode: BrainMode = BrainMode.OBSERVER
    read_only: bool = True
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    intelligence: IntelligenceConfig = field(default_factory=IntelligenceConfig)
    machine_learning: MachineLearningConfig = field(default_factory=MachineLearningConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)

    @classmethod
    def from_yaml(cls, path: str = None) -> "BrainConfig":
        if path is None:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            path = os.path.join(root, "config", "brain.yaml")

        raw: Dict[str, Any] = {}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}

        b = raw.get("brain", {})
        mode_val = BrainMode(str(b.get("mode", "OBSERVER")).upper())
        read_only = bool(b.get("read_only", True))
        if mode_val == BrainMode.OBSERVER and not read_only:
            raise ValueError("OBSERVER mode must have read_only=true")

        db_raw = raw.get("database", {})
        intel_raw = raw.get("intelligence", {})
        ml_raw = raw.get("machine_learning", {})
        safe_raw = raw.get("safety", {})

        safety = SafetyConfig(**{k: bool(safe_raw.get(k, False)) for k in SafetyConfig.__dataclass_fields__})
        safety.validate()

        return cls(
            name=str(b.get("name", "T.R Technology AI Brain")),
            version=str(b.get("version", "1.0.0")),
            enabled=bool(b.get("enabled", True)),
            mode=mode_val,
            read_only=read_only,
            database=DatabaseConfig(
                engine=str(db_raw.get("engine", "sqlite")),
                path=str(db_raw.get("path", "database/tr_brain.db")),
                save_all_signals=bool(db_raw.get("save_all_signals", True)),
                save_rejected_signals=bool(db_raw.get("save_rejected_signals", True)),
                save_order_events=bool(db_raw.get("save_order_events", True)),
            ),
            intelligence=IntelligenceConfig(
                market_snapshot=bool(intel_raw.get("market_snapshot", True)),
                feature_engineering=bool(intel_raw.get("feature_engineering", True)),
                trade_autopsy=bool(intel_raw.get("trade_autopsy", True)),
                mistake_detection=bool(intel_raw.get("mistake_detection", True)),
                mfe_mae_tracking=bool(intel_raw.get("mfe_mae_tracking", True)),
                post_exit_tracking=bool(intel_raw.get("post_exit_tracking", True)),
                post_exit_minutes=int(intel_raw.get("post_exit_minutes", 180)),
                pattern_analysis=bool(intel_raw.get("pattern_analysis", True)),
            ),
            machine_learning=MachineLearningConfig(
                enabled=bool(ml_raw.get("enabled", False)),
                training_enabled=bool(ml_raw.get("training_enabled", False)),
                prediction_enabled=bool(ml_raw.get("prediction_enabled", False)),
                baseline=str(ml_raw.get("baseline", "logistic_regression")),
                candidate=str(ml_raw.get("candidate", "xgboost")),
                live_filtering=bool(ml_raw.get("live_filtering", False)),
            ),
            safety=safety,
        )
