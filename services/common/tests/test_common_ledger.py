from __future__ import annotations

import threading
from pathlib import Path

import pytest

from andaaz_common import BudgetExceededError, CostLedger, JevDecision, estimate_cost_usd

PRO = "us.amazon.nova-2-pro-v1:0"
LITE = "us.amazon.nova-2-lite-v1:0"


def test_token_pricing() -> None:
    assert estimate_cost_usd(PRO, 1_000_000, 1_000_000) == pytest.approx(1.25 + 10.0)
    assert estimate_cost_usd(LITE, 1_000_000, 1_000_000) == pytest.approx(0.30 + 2.50)
    assert estimate_cost_usd(LITE, 2000, 500) == pytest.approx(2000 * 0.30e-6 + 500 * 2.5e-6)
    assert estimate_cost_usd("jev-latest", 1_000_000, 999) == pytest.approx(0.05)


def test_media_pricing() -> None:
    assert estimate_cost_usd("us.twelvelabs.pegasus-1-5-v1:0", media_seconds=600) == pytest.approx(0.30)
    assert estimate_cost_usd("us.twelvelabs.marengo-embed-3-0-v1:0", media_seconds=300) == pytest.approx(0.20)
    assert estimate_cost_usd("aws-transcribe", media_seconds=60) == pytest.approx(0.024)
    assert estimate_cost_usd("us.twelvelabs.pegasus-1-5-v1:0", input_tokens=10**6) == 0.0


def test_unknown_model_is_priced_conservatively() -> None:
    assert estimate_cost_usd("mystery-model", 1_000_000, 0) == pytest.approx(1.25)
    assert estimate_cost_usd(PRO) == 0.0


def test_record_and_query(ledger: CostLedger) -> None:
    cost = ledger.record_llm_call(
        purpose="orchestrator", model_id=PRO, capture_id="c1", input_tokens=10_000,
        output_tokens=2_000, latency_ms=900,
    )  # fmt: skip
    assert cost == pytest.approx(10_000 * 1.25e-6 + 2_000 * 10e-6)
    ledger.record_llm_call(purpose="x", model_id=LITE, capture_id="c1", cost_usd=0.5)
    ledger.record_llm_call(purpose="x", model_id=LITE, capture_id="c2", cost_usd=1.0, ok=False, error="boom")
    assert ledger.capture_cost("c1") == pytest.approx(cost + 0.5)
    assert ledger.capture_cost("c2") == pytest.approx(1.0)
    assert ledger.capture_cost("unknown") == 0.0
    assert ledger.session_cost() == pytest.approx(cost + 1.5)


def test_check_budget(ledger: CostLedger) -> None:
    ledger.check_budget(None, 0.0)
    ledger.check_budget("c1", 1.0)
    ledger.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=0.99)
    ledger.check_budget("c1", 1.0)
    ledger.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=0.02)
    with pytest.raises(BudgetExceededError, match="c1"):
        ledger.check_budget("c1", 1.0)
    ledger.check_budget("c2", 1.0)
    assert issubclass(BudgetExceededError, RuntimeError)


def test_session_budget(ledger: CostLedger) -> None:
    ledger.record_llm_call(purpose="p", model_id=PRO, cost_usd=3.5)
    with pytest.raises(BudgetExceededError, match="session"):
        ledger.check_session_budget(3.0)
    ledger.check_session_budget(10.0)


def test_astra_call_count(ledger: CostLedger) -> None:
    assert ledger.astra_call_count() == 0
    ledger.record_llm_call(purpose="p", model_id="us.openai.gpt-6.3-astra", capture_id="c1", cost_usd=0.1)
    ledger.record_llm_call(purpose="p", model_id="us.openai.gpt-6.3-astra", capture_id="c2", cost_usd=0.1)
    ledger.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=0.1)
    assert ledger.astra_call_count() == 2
    assert ledger.astra_call_count("c1") == 1
    assert ledger.astra_call_count("none") == 0


def test_record_decision_and_summary(ledger: CostLedger) -> None:
    decision = JevDecision(
        point="J1_tier", answers={"tier": "nova_lite"}, confidences={"tier": 0.9},
        min_confidence=0.9, provider="jev", latency_ms=40,
    )  # fmt: skip
    ledger.record_decision(decision, capture_id="c1", state_chars=120)
    ledger.record_decision(decision.model_copy(update={"provider": "static_rule"}), capture_id="c2")
    ledger.record_llm_call(purpose="a", model_id=PRO, capture_id="c1", cost_usd=1.0, latency_ms=100)
    ledger.record_llm_call(purpose="b", model_id=LITE, capture_id="c1", cost_usd=0.5, latency_ms=300, ok=False)
    summary = ledger.summary("c1")
    assert summary["calls"] == 2
    assert summary["cost_usd"] == pytest.approx(1.5)
    assert summary["failed_calls"] == 1
    assert summary["avg_latency_ms"] == pytest.approx(200.0)
    assert summary["by_model"][PRO] == {"calls": 1, "cost_usd": 1.0}
    assert summary["by_purpose"]["b"]["calls"] == 1
    assert summary["jev_decisions"] == {"jev": 1}
    assert summary["astra_calls"] == 0
    overall = ledger.summary()
    assert overall["jev_decisions"] == {"jev": 1, "static_rule": 1}
    assert overall["capture_id"] is None


def test_file_ledger_persists_and_creates_parent_dirs(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "dir" / "ledger.sqlite"
    first = CostLedger(path)
    first.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=2.0)
    first.close()
    second = CostLedger(path)
    assert second.capture_cost("c1") == pytest.approx(2.0)
    assert second.session_cost() == 0.0


def test_none_and_memory_paths_are_in_memory() -> None:
    assert CostLedger(None).path == ":memory:"
    assert CostLedger(":memory:").capture_cost("x") == 0.0


def test_thread_safety(ledger: CostLedger) -> None:
    def work() -> None:
        for _ in range(50):
            ledger.record_llm_call(purpose="t", model_id=LITE, capture_id="c", cost_usd=0.01)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert ledger.summary("c")["calls"] == 400
    assert ledger.capture_cost("c") == pytest.approx(4.0)
