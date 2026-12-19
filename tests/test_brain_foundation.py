"""Unit tests for Step 03 AI Brain Foundation (config, events, queue, controller)."""
import pytest

from brain.config import BrainConfig, BrainMode, SafetyConfig
from brain.controller import AIBrainController
from brain.events import BrainEvent, BrainEventType, ExitReason
from brain.event_queue import BrainEventQueue


def test_brain_yaml_loads_in_observer_mode():
    cfg = BrainConfig.from_yaml()
    assert cfg.enabled is True
    assert cfg.mode == BrainMode.OBSERVER
    assert cfg.read_only is True
    assert cfg.safety.direct_exchange_access is False
    assert cfg.safety.can_open_position is False
    assert cfg.safety.can_close_position is False
    assert cfg.safety.can_modify_stop_loss is False
    assert cfg.safety.can_increase_leverage is False
    assert cfg.safety.can_increase_risk is False


def test_safety_config_rejects_unsafe_flags():
    with pytest.raises(ValueError, match="Unsafe AI Brain safety flags"):
        SafetyConfig(direct_exchange_access=True).validate()

    with pytest.raises(ValueError, match="Unsafe AI Brain safety flags"):
        SafetyConfig(can_modify_stop_loss=True).validate()


def test_event_queue_is_non_blocking_and_deduplicates():
    q = BrainEventQueue(maxsize=10)
    received = []
    q.register_handler(lambda ev: received.append(ev.event_id))
    q.start()
    try:
        ev1 = BrainEvent(
            event_type=BrainEventType.SIGNAL_GENERATED,
            symbol="SOLUSDT",
            signal_id="SIG-001",
            direction="LONG",
        )
        assert q.enqueue(ev1) is True
        # Duplicate event_id must be ignored
        assert q.enqueue(ev1) is False
        q.flush()
        assert received == [ev1.event_id]
        stats = q.stats()
        assert stats["processed"] == 1
        assert stats["duplicates"] == 1
        assert stats["errors"] == 0
    finally:
        q.stop()


def test_event_queue_isolates_handler_errors():
    q = BrainEventQueue(maxsize=10)
    ok_events = []

    def bad_handler(_ev):
        raise RuntimeError("simulated handler failure")

    q.register_handler(bad_handler)
    q.register_handler(lambda ev: ok_events.append(ev.symbol))
    q.start()
    try:
        ev = BrainEvent(event_type=BrainEventType.EXIT_COMPLETED, symbol="INJUSDT", reason_code=ExitReason.INITIAL_SL.value)
        assert q.enqueue(ev) is True
        q.flush()
        assert ok_events == ["INJUSDT"]
        assert q.stats()["errors"] == 1
    finally:
        q.stop()


def test_controller_observer_mode_does_not_alter_signals():
    ctrl = AIBrainController()
    seen = []
    ctrl.register_handler(lambda ev: seen.append(ev.to_dict()))
    ctrl.start()
    try:
        decision = ctrl.evaluate_signal({"signal_id": "SIG-999", "symbol": "SOLUSDT"})
        assert decision["mode"] == "OBSERVER"
        assert decision["decision_applied"] is False
        assert decision["action"] == "OBSERVE_ONLY"

        ctrl.emit(BrainEvent(event_type=BrainEventType.SIGNAL_ACCEPTED, symbol="SOLUSDT", signal_id="SIG-999"))
        ctrl.event_queue.flush()
        assert len(seen) == 1
        assert seen[0]["event_type"] == "SIGNAL_ACCEPTED"
        assert ctrl.health()["read_only"] is True
    finally:
        ctrl.stop()
