"""neuro.core.state — NeuroState (§28).

Форма фиксирована с первого дня; типизация секций — по фазам (§37.5).
Reducer использует только event.timestamp, никогда time.time() (§9.3).
"""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from neuro.core.events import Event

STATE_SCHEMA_VERSION = 1


class RuntimeStatus(str, Enum):
    BOOTING = "booting"
    ACTIVE = "active"
    SLEEP = "sleep"


class IdentitySection(BaseModel):
    """Форма по §6. Наполнение — identity.py."""
    model_config = ConfigDict(extra="forbid")

    name: str = ""
    creator: str = ""
    creator_role: str = ""
    origin: str = ""
    core_identity: str = ""
    identity_version: int = 0
    loaded: bool = False


class RuntimeSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: RuntimeStatus = RuntimeStatus.BOOTING
    started_at: float | None = None
    loop_ready: bool = False
    last_snapshot_at: float | None = None


class SafetySection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sandbox_active: bool = False   # Phase 1 (§20.2)
    guardian_active: bool = False  # Phase 9
    mode: str = "PRIVATE"          # "STREAM" | "PRIVATE"


class NeuroState(BaseModel):
    """Единое состояние Neuro. 15 секций §28."""
    model_config = ConfigDict(extra="forbid")

    schema_version: int = STATE_SCHEMA_VERSION

    # Наполненные в Phase 0
    identity: IdentitySection = Field(default_factory=IdentitySection)
    runtime: RuntimeSection = Field(default_factory=RuntimeSection)
    safety: SafetySection = Field(default_factory=SafetySection)

    # Заглушки: форма из §28, типизация — в своей фазе
    self_model: dict[str, Any] = Field(default_factory=dict)        # Phase 5
    world: dict[str, Any] = Field(default_factory=dict)             # Phase 2
    focus: dict[str, Any] = Field(default_factory=dict)             # Phase 3
    goal: dict[str, Any] = Field(default_factory=dict)              # Phase 6
    priorities: dict[str, Any] = Field(default_factory=dict)       # Phase 6
    emotion: dict[str, Any] = Field(default_factory=dict)           # Phase 5
    relationships: dict[str, Any] = Field(default_factory=dict)     # Phase 5
    memory_context: dict[str, Any] = Field(default_factory=dict)    # Phase 4
    skills: dict[str, Any] = Field(default_factory=dict)            # Phase 4
    current_action: dict[str, Any] = Field(default_factory=dict)    # Phase 1
    expected_state: dict[str, Any] = Field(default_factory=dict)    # Phase 1
    observed_state: dict[str, Any] = Field(default_factory=dict)    # Phase 1

    # ─── Snapshot ───

    def to_snapshot(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @classmethod
    def from_snapshot(cls, data: dict[str, Any]) -> "NeuroState":
        """Restore. Чужая версия — ошибка, не тихая интерпретация."""
        version = data.get("schema_version")
        if version != STATE_SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported state snapshot version: {version!r}; "
                f"expected {STATE_SCHEMA_VERSION}. Миграции — с v2 (§9.4)."
            )
        return cls.model_validate(data)

    # ─── Reducer ───

    def apply(self, event: Event) -> None:
        """Live и replay-хвост (§9.3): только event.timestamp.
        Неизвестные типы игнорируются: это будущее, не порча."""
        t = event.type
        if t == "Started":
            # Boot идемпотентен поверх replayed ACTIVE (§27).
            self.runtime.started_at = event.timestamp
            self.runtime.status = RuntimeStatus.BOOTING
            self.runtime.loop_ready = False
        elif t == "LoopReady":
            self.runtime.loop_ready = True
            self.runtime.status = RuntimeStatus.ACTIVE
        elif t == "SnapshotSaved":
            self.runtime.last_snapshot_at = event.timestamp
        elif t == "SystemShutdown":
            self.runtime.status = RuntimeStatus.SLEEP
            self.runtime.loop_ready = False
        elif t == "IdentityLoaded":
            self.identity.loaded = True
        elif t == "PlanStarted":
            # Phase 3 (state-aware planning): прогресс плана в focus
            # (секция §28 Phase 3), читается планировщиком и snapshot'ом.
            self.focus = {
                "plan": event.payload.get("plan"),
                "goal": event.payload.get("goal"),
                "steps": event.payload.get("steps"),
                "status": "running",
                "step_index": 0,
                "updated_at": event.timestamp,
            }
        elif t == "PlanStepStarted":
            if self.focus.get("plan") == event.payload.get("plan"):
                self.current_action = {
                    "plan": event.payload.get("plan"),
                    "step": event.payload.get("step"),
                    "kind": event.payload.get("kind"),
                    "started_at": event.timestamp,
                }
        elif t == "PlanStepDone":
            if self.focus.get("plan") == event.payload.get("plan"):
                self.focus["step_index"] = (
                    event.payload.get("index") or 0) + 1
                self.focus["last_step"] = event.payload.get("step")
                self.focus["updated_at"] = event.timestamp
                self.current_action = {}
        elif t == "PlanPaused":
            if self.focus.get("plan") == event.payload.get("plan"):
                self.focus["status"] = "paused"
                self.focus["resume_index"] = event.payload.get("next_index")
                self.focus["resume_step"] = event.payload.get("next_step")
                self.focus["updated_at"] = event.timestamp
        elif t == "PlanResumed":
            if self.focus.get("plan") == event.payload.get("plan"):
                self.focus["status"] = "running"
                self.focus["updated_at"] = event.timestamp
        elif t == "VerificationCompleted":
            self.observed_state = {
                "last_verdict": event.payload.get("verdict"),
                "at": event.timestamp,
            }
        elif t == "ActionFailed":
            self.observed_state = {
                "last_action_failed": event.payload.get("error"),
                "at": event.timestamp,
            }
        elif t == "ActionBlocked":
            self.observed_state = {
                "last_blocked": event.payload.get("reason"),
                "at": event.timestamp,
            }
        elif t == "PersonaGrowthChanged":
            # Phase 5 (§7 Growth): дрейф черт от опыта — в self_model.
            self.self_model = {
                "traits": event.payload.get("traits", {}),
                "drift": event.payload.get("applied", {}),
                "updated_at": event.timestamp,
            }
        elif t == "PersonaGrowthChanged":
            # Phase 5 (§7 Growth): дрейф черт от опыта — в self_model.
            self.self_model = {
                "traits": event.payload.get("traits", {}),
                "applied": event.payload.get("applied", {}),
                "updated_at": event.timestamp,
            }
        elif t == "EmotionChanged":
            # Phase 5 (§11): эмоции как состояние системы. payload несёт
            # снимок 6 компонентов от EmotionEngine.
            emotion = {k: v for k, v in event.payload.items()
                       if k in ("valence", "arousal", "frustration",
                                "confidence", "curiosity",
                                "attention_need")}
            emotion["updated_at"] = event.timestamp
            self.emotion = emotion