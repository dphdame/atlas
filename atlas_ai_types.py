"""Frozen data contracts, enums, and strict schemas for ATLAS Local-AI.

Zero network imports. Domain-agnostic and strictly public-safe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Generic, Literal, Mapping, Optional, Tuple, TypeVar

T = TypeVar("T")


class FramingPreset(str, Enum):
    STANCE = "stance"
    BARRIERS_FACILITATORS = "barriers_vs_facilitators"
    EXPERIENCE_DIRECTION = "experience_direction"
    CHANGE_OVER_TIME = "change_over_time"
    CUSTOM = "custom"


STANCE_LABELS: Tuple[str, ...] = ("supportive", "critical", "mixed", "neutral", "unclear")
BARRIER_FACILITATOR_LABELS: Tuple[str, ...] = ("barrier", "facilitator", "mixed", "neither", "unclear")
EXPERIENCE_LABELS: Tuple[str, ...] = ("positive", "negative", "mixed", "neutral", "unclear")
CHANGE_OVER_TIME_LABELS: Tuple[str, ...] = ("improved", "worsened", "unchanged", "no_comparison", "unclear")

PRESET_LABELS: Mapping[FramingPreset, Tuple[str, ...]] = {
    FramingPreset.STANCE: STANCE_LABELS,
    FramingPreset.BARRIERS_FACILITATORS: BARRIER_FACILITATOR_LABELS,
    FramingPreset.EXPERIENCE_DIRECTION: EXPERIENCE_LABELS,
    FramingPreset.CHANGE_OVER_TIME: CHANGE_OVER_TIME_LABELS,
}


@dataclass(frozen=True)
class Endpoint:
    scheme: str
    host: str
    port: int
    resolved_ip: str
    family: int
    allow_internal: bool
    is_loopback: bool
    canonical_url: str


@dataclass(frozen=True)
class ModelIdentity:
    name: str
    digest: str
    show_sha256: str
    show_metadata: Mapping[str, Any] = field(default_factory=dict)
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    is_local_verified: bool = False
    ollama_version: str = ""


@dataclass(frozen=True)
class Completion:
    raw_text: str
    parsed_json: Mapping[str, Any]
    response_sha256: str
    model_name: str
    model_digest: str
    latency_ms: float
    done_reason: str = "stop"
    request_sha256: str = ""
    generation_options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RowKey:
    source_id: str
    unit_id: str
    turn_id: int


@dataclass(frozen=True)
class Sentence:
    sentence_id: int
    row_key: RowKey
    start: int
    end: int
    text: str
    source_sha256: str
    turn_text_sha256: str
    evidence_type: str
    speaker: str = ""
    metadata: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EvidenceSpan:
    sentence_id: int
    row_key: RowKey
    start: int
    end: int
    text: str
    source_sha256: str
    turn_text_sha256: str
    evidence_type: str


@dataclass(frozen=True)
class Quarantine:
    claim_id: str
    reason_code: str
    response_sha256: str
    detail: str = ""


@dataclass(frozen=True)
class Batch(Generic[T]):
    accepted: Tuple[T, ...]
    quarantined: Tuple[Quarantine, ...]
    total_attempted: int
    status: Literal["complete", "partial", "unavailable", "empty"] = "complete"
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FramingLabelSpec:
    label: str
    definition: str


@dataclass(frozen=True)
class FramingSpec:
    preset: FramingPreset
    labels: Tuple[FramingLabelSpec, ...]
    prompt_anchor: str = ""


@dataclass(frozen=True)
class TopicRuleV21:
    id: str
    name: str
    description: str
    roots_en: Tuple[str, ...] = ()
    roots_es: Tuple[str, ...] = ()
    context_fences: Tuple[str, ...] = ()
    exclude_fences: Tuple[str, ...] = ()
    include_examples: Tuple[str, ...] = ()
    exclude_examples: Tuple[str, ...] = ()
    match_mode: str = "prefix"


@dataclass(frozen=True)
class CodebookV21:
    project: str
    version: str
    domains: Tuple[TopicRuleV21, ...]
    framing: FramingSpec
    canonical_sha256: str
    raw_dict: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TopicAssignment:
    assignment_id: str
    row_key: RowKey
    domain_id: str
    domain_name: str
    frame_label: str
    evidence: Tuple[EvidenceSpan, ...]
    origin: Literal["ai", "ai_rescue"]
    confidence: str = "medium"
    rationale: str = ""
    review_state: Literal["unreviewed", "accepted", "rejected"] = "unreviewed"


@dataclass(frozen=True)
class SpeakerPosition:
    participant_key: str
    source_id: str
    speaker: str
    position: Literal["support", "oppose", "mixed", "unclear"]
    evidence: Tuple[EvidenceSpan, ...]


@dataclass(frozen=True)
class ConsensusFinding:
    finding_id: str
    domain_id: str
    domain_name: str
    proposition: str
    speaker_positions: Tuple[SpeakerPosition, ...]
    observed_support: int
    observed_oppose: int
    observed_mixed: int
    observed_unknown: int
    majority_position: Optional[str]
    minority_evidence: Tuple[EvidenceSpan, ...]
    status: str
    review_state: Literal["unreviewed", "accepted", "rejected"] = "unreviewed"


@dataclass(frozen=True)
class GroupingSpec:
    group_column: Optional[str] = None
    wave_column: Optional[str] = None
    file_group_map: Mapping[str, str] = field(default_factory=dict)
    file_wave_map: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ComparisonCell:
    domain_id: str
    domain_name: str
    group_label: str
    wave_label: str
    unit_numerator: int
    unit_denominator: int
    presence: bool
    matching_entry_count: int
    frame_counts: Mapping[str, int]
    evidence: Tuple[EvidenceSpan, ...]
    summary: str = ""


@dataclass(frozen=True)
class ComparisonMatrix:
    analysis_unit: Literal["group", "individual"]
    groups: Tuple[str, ...]
    waves: Tuple[str, ...]
    cells: Tuple[ComparisonCell, ...]
    missing_metadata_rows: int = 0
    guardrail_note: str = ""


@dataclass(frozen=True)
class ReportedPathway:
    pathway_id: str
    row_key: RowKey
    participant_key: str
    domain_id: str
    cause: str
    effect: str
    cause_evidence: Tuple[EvidenceSpan, ...]
    effect_evidence: Tuple[EvidenceSpan, ...]
    attribution_evidence: Tuple[EvidenceSpan, ...]
    modality: Literal["explicit", "qualified"]
    attribution_label: Literal["participant-reported"] = "participant-reported"
    review_state: Literal["unreviewed", "accepted", "rejected"] = "unreviewed"


@dataclass(frozen=True)
class AnnotationKey:
    row_key: RowKey
    domain_id: str


@dataclass(frozen=True)
class Annotation:
    key: AnnotationKey
    label: Optional[str]
    status: Literal["present", "missing", "abstained", "quarantined"] = "present"


@dataclass(frozen=True)
class CalibrationMetrics:
    n_paired: int
    kappa: Optional[float]
    kappa_reason: str
    precision: Optional[float]
    recall: Optional[float]
    f1: Optional[float]
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    missing_ai: int = 0
    abstained_ai: int = 0
    quarantined_ai: int = 0


@dataclass(frozen=True)
class CalibrationReport:
    universe_size: int
    per_label: Mapping[str, CalibrationMetrics]
    macro_precision: Optional[float]
    macro_recall: Optional[float]
    macro_f1: Optional[float]
    defined_label_count: int
    undefined_label_count: int
    micro_precision: Optional[float]
    micro_recall: Optional[float]
    micro_f1: Optional[float]
    overall_kappa: Optional[float]
    overall_kappa_reason: str
    disagreements: Tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class AssignmentDiff:
    key: AnnotationKey
    category: Literal["both_positive", "deterministic_only", "ai_only", "both_negative", "ai_unavailable"]
    deterministic_evidence: Tuple[str, ...]
    ai_evidence: Tuple[EvidenceSpan, ...]
    ai_frame: Optional[str] = None
