"""Contract tests: Phase 5.3 — Persona model + Relationship Memory (§12/§13)."""
from __future__ import annotations

import pytest

from neuro.memory.relationships import RelationshipStore
from neuro.persona.model import DRIFT_CAP, PersonaState, apply_growth


# ─── Persona (§12: черты как состояние) ───


def test_persona_baseline_matches_spec_traits():
    """§12: остроумная, дерзкая, умеренно саркастичная, чёрный юмор..."""
    p = PersonaState()
    assert p.wit >= 0.7          # остроумная
    assert p.sass >= 0.6         # дерзкая
    assert 0.4 <= p.sarcasm <= 0.7   # умеренно саркастичная
    assert p.boldness >= 0.6     # может спорить и говорить «нет»
    assert p.emotionality >= 0.6 # эмоциональная


def test_growth_success_raises_boldness_drops_caution():
    """§7: рост от опыта — успех укрепляет решимость."""
    p = PersonaState()
    before_boldness = p.boldness
    before_caution = p.caution

    applied = apply_growth(p, "success")

    assert applied["boldness"] > 0
    assert applied["caution"] < 0
    assert p.boldness > before_boldness
    assert p.caution < before_caution


def test_growth_failure_raises_caution():
    p = PersonaState()
    before_caution = p.caution

    apply_growth(p, "failure")

    assert p.caution > before_caution


def test_growth_drift_capped_from_baseline():
    """Дрейф ограничен ±DRIFT_CAP от базовой линии: 20 успехов подряд
    не превращают Нейро в другую личность (§7)."""
    p = PersonaState()
    for _ in range(20):
        apply_growth(p, "success")

    drift = p.drift["boldness"]
    assert abs(drift) <= DRIFT_CAP + 0.001
    # черта не вышла за [0, 1]
    assert 0.0 <= p.boldness <= 1.0


def test_growth_unknown_outcome_is_noop():
    p = PersonaState()
    applied = apply_growth(p, "что-то странное")
    assert applied == {}


# ─── Relationship Memory (§13: 7 параметров, градуальные сдвиги) ───


def test_relationship_creator_gets_special_place(tmp_path):
    """§13: «Особое место занимает создатель Neuro»."""
    store = RelationshipStore(tmp_path / "memory")
    creator = store.get("Айдар", creator=True, now=100.0)

    assert creator["trust"] >= 0.7
    assert creator["affection"] >= 0.6
    assert creator["familiarity"] >= 0.7


def test_relationship_touch_is_gradual(tmp_path):
    """§13: «Отношение изменяется постепенно» — один успех сдвигает
    familiarity чуть-чуть, не до единицы."""
    store = RelationshipStore(tmp_path / "memory")
    person = store.get("Айдар", creator=True, now=100.0)
    before = person["familiarity"]

    store.touch("Айдар", outcome="success", now=150.0)
    after = store.load()["Айдар"]["familiarity"]

    assert after > before
    assert after - before < 0.1  # градуально
    assert 0.0 <= after <= 1.0


def test_relationship_persists_across_store_instances(tmp_path):
    store = RelationshipStore(tmp_path / "memory")
    store.touch("Айдар", outcome="success", now=150.0)

    reopened = RelationshipStore(tmp_path / "memory")
    person = reopened.load()["Айдар"]
    assert person["interactions"] >= 1


def test_relationship_store_roundtrip(tmp_path):
    store = RelationshipStore(tmp_path / "memory")
    person = store.get("Айдар", creator=True, now=100.0)
    assert person["name"] == "Айдар"
    assert person["source"] == "relationship_memory"  # §8.1 provenance
    reopened = RelationshipStore(tmp_path / "memory")
    person = reopened.load()["Айдар"]
    assert person["name"] == "Айдар"
    assert person["source"] == "relationship_memory"
