"""D01/D02 — Kiểu dữ liệu và API công khai cho bộ sinh CV giả lập."""

from scripts.synth.specs import (
    DEFAULT_SYNTH_SEED,
    MAX_GENERATION_ATTEMPTS,
    EntityRecall,
    GenerationRecord,
    PiiGold,
    PiiRecallReport,
    PIIValues,
    PositionSpec,
    SyntheticSpec,
)

__all__ = [
    "DEFAULT_SYNTH_SEED",
    "MAX_GENERATION_ATTEMPTS",
    "EntityRecall",
    "GenerationRecord",
    "PIIValues",
    "PiiGold",
    "PiiRecallReport",
    "PositionSpec",
    "SyntheticSpec",
]
