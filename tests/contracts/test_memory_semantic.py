"""Contract tests: Phase 4.2 — Semantic Memory + консолидация (§8)."""
from __future__ import annotations

import json

from neuro.memory.consolidation import consolidate, error_signature
from neuro.memory.semantic import SemanticStore


# ─── SemanticStore ───


def test_semantic_store_roundtrip(tmp_path):
    store = SemanticStore(tmp_path / "memory")
    fact = store.upsert_fact("sig-1", {
        "topic": "recurring_failure",
        "text": "повторяющийся сбой",
        "count": 2,
        "confidence": 0.7,
    })

    facts = store.facts()
    assert len(facts) == 1
    assert facts[0]["signature"] == "sig-1"
    assert facts[0]["count"] == 2
    assert fact["signature"] == "sig-1"


def test_semantic_store_upsert_by_signature(tmp_path):
    store = SemanticStore(tmp_path / "memory")
    store.upsert_fact("sig-1", {"count": 2, "timestamp": 100.0})
    store.upsert_fact("sig-1", {"count": 3, "timestamp": 200.0})

    facts = store.facts()
    assert len(facts) == 1  # не задублировался
    assert facts[0]["count"] == 3
    assert facts[0]["timestamp"] == 200.0


def test_semantic_store_filter_by_topic(tmp_path):
    store = SemanticStore(tmp_path / "memory")
    store.upsert_fact("sig-a", {"topic": "recurring_failure"})
    store.upsert_fact("sig-b", {"topic": "layout_note"})

    assert len(store.facts()) == 2
    assert len(store.facts(topic="recurring_failure")) == 1
    assert store.facts(topic="recurring_failure")[0]["signature"] == "sig-a"


# ─── Сигнатуры ───


def test_signature_groups_same_pattern_different_numbers():
    a = error_signature("digit_4: partial after retry (in=0.0003)")
    b = error_signature("digit_7: partial after retry (in=0.0001)")
    assert a == b
    assert a == "digit_#: partial after retry (in=#.#)"


def test_signature_groups_different_misreads_of_same_word():
    a = error_signature("words not visible: ['Neuro!']")
    b = error_signature("words not visible: ['Привет,']")
    assert a == b  # содержимое скобок [...] — одна сигнатура


def test_signature_separates_different_failure_types():
    a = error_signature("digit_4: partial after retry")
    b = error_signature("verify_text: words not visible")
    assert a != b


# ─── Консолидация ───


def _write_log(tmp_path, failures):
    log = tmp_path / "events.jsonl"
    lines = []
    for i, error in enumerate(failures):
        lines.append(json.dumps({
            "id": i, "timestamp": 1000.0 + i, "type": "ScenarioFailed",
            "priority": 2, "payload": {"error": error},
        }))
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return log


def test_consolidation_extracts_recurring_failure(tmp_path):
    store = SemanticStore(tmp_path / "memory")
    log = _write_log(tmp_path, [
        "digit_4: partial after retry (in=0.0003)",
        "digit_7: partial after retry (in=0.0001)",
        "verify_text: words not visible on screen",
    ])

    facts = consolidate(store, log, now=5000.0)

    recurring = [f for f in facts if f["signature"].startswith("digit_#:")]
    assert len(recurring) == 1
    assert recurring[0]["count"] == 2
    # одиночное падение (меньше min_repeats) не попало
    assert all("verify_text" not in f["signature"] for f in facts)


def test_consolidation_is_idempotent(tmp_path):
    store = SemanticStore(tmp_path / "memory")
    log = _write_log(tmp_path, [
        "digit_4: partial after retry",
        "digit_7: partial after retry",
    ])

    first = consolidate(store, log, now=5000.0)
    second = consolidate(store, log, now=6000.0)

    assert len(first) == 1 and len(second) == 1
    assert len(store.facts()) == 1  # не задублировалось
    assert store.facts()[0]["timestamp"] == 6000.0  # обновился
