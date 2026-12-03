"""YAML v2.1 codebook & domain-neutral framing rubric loader for ATLAS Local-AI.

Zero network imports. Preserves 100% backward compatibility with legacy v1.0/v1.1/v2.0
ATLAS codebooks while supporting keyword-free plain-English definitions and operational
framing anchors.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Mapping, Sequence, Tuple, Union

import yaml

from atlas_ai_types import (
    BARRIER_FACILITATOR_LABELS,
    CHANGE_OVER_TIME_LABELS,
    EXPERIENCE_LABELS,
    STANCE_LABELS,
    CodebookV21,
    FramingLabelSpec,
    FramingPreset,
    FramingSpec,
    TopicRuleV21,
)

PRESET_DISPLAY_NAMES: Mapping[FramingPreset, str] = {
    FramingPreset.STANCE: "For or against (Stance)",
    FramingPreset.BARRIERS_FACILITATORS: "What helped vs. what got in the way",
    FramingPreset.CHANGE_OVER_TIME: "Whether things got better or worse (compared with before)",
    FramingPreset.EXPERIENCE_DIRECTION: "Positive vs. negative experience",
    FramingPreset.CUSTOM: "Custom sorting rules",
}

SUPPORTED_VERSIONS = frozenset({"1.0", "1.0.0", "1.1", "1.1.0", "2.0", "2.0.0", "2.1", "2.1.0"})
_PURE_TONE_WORDS = frozenset({"good", "bad", "positive", "negative", "happy", "sad", "nice", "mean", "ok", "fine"})

_PRESET_SPECS: Dict[FramingPreset, FramingSpec] = {
    FramingPreset.STANCE: FramingSpec(
        preset=FramingPreset.STANCE,
        labels=(
            FramingLabelSpec(
                "supportive",
                "The speaker says they approve of, want to keep, or recommend the topic being discussed.",
            ),
            FramingLabelSpec(
                "critical",
                "The speaker says they disapprove of the topic, object to it, or want it changed or stopped, even if phrased politely.",
            ),
            FramingLabelSpec(
                "mixed",
                "One cited sentence contains both an approval and an objection about the same topic.",
            ),
            FramingLabelSpec(
                "neutral",
                "The speaker describes or asks about the topic factually without stating approval or disapproval.",
            ),
            FramingLabelSpec(
                "unclear",
                "The wording is too vague or ambiguous to determine stance without guessing.",
            ),
        ),
        prompt_anchor=(
            "Politeness, thanks, or hedging ('it is fine, but...') does not make a sentence supportive; "
            "code strictly what the speaker approves of or objects to."
        ),
    ),
    FramingPreset.BARRIERS_FACILITATORS: FramingSpec(
        preset=FramingPreset.BARRIERS_FACILITATORS,
        labels=(
            FramingLabelSpec(
                "barrier",
                "The speaker names something that made it harder, slower, costlier, or impossible to do or get what they needed.",
            ),
            FramingLabelSpec(
                "facilitator",
                "The speaker names something that made it easier, faster, cheaper, or possible to do or get what they needed.",
            ),
            FramingLabelSpec(
                "mixed",
                "The same sentence names both a hindrance and something that helped.",
            ),
            FramingLabelSpec(
                "neither",
                "The topic is present, but the sentence does not say anything made things easier or harder.",
            ),
            FramingLabelSpec(
                "unclear",
                "The wording is too vague to judge whether something helped or got in the way.",
            ),
        ),
        prompt_anchor=(
            "A complaint about something missing ('there was no one to call') is a barrier, not 'neither'."
        ),
    ),
    FramingPreset.EXPERIENCE_DIRECTION: FramingSpec(
        preset=FramingPreset.EXPERIENCE_DIRECTION,
        labels=(
            FramingLabelSpec(
                "positive",
                "The speaker says their situation or experience improved, worked well, or directly helped them.",
            ),
            FramingLabelSpec(
                "negative",
                "The speaker says their situation worsened, failed to work, caused difficulty, or left a gap, even if phrased politely.",
            ),
            FramingLabelSpec(
                "mixed",
                "The same sentence describes both a concrete improvement or help and a concrete difficulty or gap.",
            ),
            FramingLabelSpec(
                "neutral",
                "The speaker describes a situation factually without saying it improved, helped, worsened, or caused difficulty.",
            ),
            FramingLabelSpec(
                "unclear",
                "The wording is too vague or ambiguous to judge the direction of the speaker's experience.",
            ),
        ),
        prompt_anchor=(
            "Polite words or resignation ('at least I am used to waiting') are NOT positive unless "
            "the speaker states the situation itself improved or helped."
        ),
    ),
    FramingPreset.CHANGE_OVER_TIME: FramingSpec(
        preset=FramingPreset.CHANGE_OVER_TIME,
        labels=(
            FramingLabelSpec(
                "improved",
                "The speaker says their situation or experience got better compared with before.",
            ),
            FramingLabelSpec(
                "worsened",
                "The speaker says their situation or experience got harder or worse compared with before, even if phrased politely.",
            ),
            FramingLabelSpec(
                "unchanged",
                "The speaker says their situation stayed much the same compared with before.",
            ),
            FramingLabelSpec(
                "no_comparison",
                "The speaker describes a situation without comparing it to an earlier point in time.",
            ),
            FramingLabelSpec(
                "unclear",
                "The wording is too vague to judge whether anything changed compared with before.",
            ),
        ),
        prompt_anchor=(
            "Polite wording or gratitude does not mean 'improved'. Code 'improved', 'worsened', or 'unchanged' "
            "only when the speaker compares their situation to an earlier point in time; otherwise use 'no_comparison'."
        ),
    ),
}

_PRESET_ALIASES: Dict[str, FramingPreset] = {
    "stance": FramingPreset.STANCE,
    "barriers_vs_facilitators": FramingPreset.BARRIERS_FACILITATORS,
    "barriers_facilitators": FramingPreset.BARRIERS_FACILITATORS,
    "experience_direction": FramingPreset.EXPERIENCE_DIRECTION,
    "change_over_time": FramingPreset.CHANGE_OVER_TIME,
}


class CodebookValidationError(ValueError):
    """Raised when a YAML codebook or framing specification violates v2.1 contracts."""


def _str_tuple(raw: Any) -> Tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        s = raw.strip()
        return (s,) if s else ()
    if isinstance(raw, (list, tuple)):
        out: List[str] = []
        for item in raw:
            if item is None:
                continue
            s = str(item).strip()
            if s:
                out.append(s)
        return tuple(out)
    raise CodebookValidationError(f"Expected string list, got {type(raw).__name__}.")


def get_framing_preset(preset: Union[str, FramingPreset]) -> FramingSpec:
    if isinstance(preset, FramingPreset):
        if preset == FramingPreset.CUSTOM:
            raise CodebookValidationError("Use build_custom_framing() to construct a custom framing.")
        return _PRESET_SPECS[preset]
    key = str(preset or "").strip().lower()
    if key not in _PRESET_ALIASES:
        raise CodebookValidationError(
            f"Unknown framing preset {preset!r}. Choose from: {sorted(_PRESET_ALIASES.keys())}."
        )
    return _PRESET_SPECS[_PRESET_ALIASES[key]]


def build_custom_framing(
    labels: Sequence[Mapping[str, str]],
    *,
    prompt_anchor: str = "",
) -> FramingSpec:
    """Validate and construct a custom framing rubric, always reserving 'unclear'."""
    if not isinstance(labels, (list, tuple)):
        raise CodebookValidationError("Custom framing labels must be a sequence of {label, definition} mappings.")

    parsed: List[FramingLabelSpec] = []
    seen_labels: set[str] = set()
    seen_defs: set[str] = set()
    has_unclear = False

    for entry in labels:
        if not isinstance(entry, Mapping):
            raise CodebookValidationError("Each custom framing entry must be a mapping.")
        raw_lbl = str(entry.get("label") or entry.get("id") or "").strip().lower()
        raw_lbl = re.sub(r"\s+", "_", raw_lbl)
        raw_def = str(entry.get("definition") or entry.get("anchor") or "").strip()

        if not raw_lbl or not re.fullmatch(r"[a-z0-9_]+", raw_lbl):
            raise CodebookValidationError(f"Invalid custom framing label: {raw_lbl!r}. Use letters, numbers, underscores.")
        if raw_lbl in seen_labels:
            raise CodebookValidationError(f"Duplicate custom framing label: {raw_lbl!r}.")
        seen_labels.add(raw_lbl)

        if raw_lbl == "unclear":
            has_unclear = True
            if not raw_def:
                raw_def = "The wording is too vague or ambiguous to assign any defined label without guessing."

        words = [w.strip(".,;:!?\"'()") for w in raw_def.split() if w.strip(".,;:!?\"'()")]
        if len(words) < 5:
            raise CodebookValidationError(
                f"Custom label {raw_lbl!r} needs a clear operational definition (at least 5 words), got: {raw_def!r}."
            )
        if all(w.lower() in _PURE_TONE_WORDS for w in words):
            raise CodebookValidationError(
                f"Custom label {raw_lbl!r} definition cannot consist solely of tone words: {raw_def!r}."
            )

        norm_def = re.sub(r"\s+", " ", raw_def.lower())
        if norm_def in seen_defs:
            raise CodebookValidationError(f"Duplicate custom framing definition for {raw_lbl!r}.")
        seen_defs.add(norm_def)
        parsed.append(FramingLabelSpec(label=raw_lbl, definition=raw_def))

    non_unclear = [p for p in parsed if p.label != "unclear"]
    if len(non_unclear) < 2 or len(non_unclear) > 5:
        raise CodebookValidationError(
            f"Custom framing requires 2 to 5 substantive labels (excluding 'unclear'); got {len(non_unclear)}."
        )

    if not has_unclear:
        parsed.append(
            FramingLabelSpec(
                label="unclear",
                definition="The wording is too vague or ambiguous to assign any defined label without guessing.",
            )
        )

    anchor = str(prompt_anchor or "").strip() or (
        "Code strictly by what the speaker says against each operational definition; do not judge by politeness alone."
    )
    return FramingSpec(preset=FramingPreset.CUSTOM, labels=tuple(parsed), prompt_anchor=anchor)


def _extract_raw_domains(data: Mapping[str, Any]) -> List[Tuple[str, Mapping[str, Any]]]:
    containers = [k for k in ("domains", "topics", "themes", "frictions") if k in data and data[k] is not None]
    if not containers:
        raise CodebookValidationError("Codebook must define a non-empty 'domains' (or legacy 'topics'/'themes'/'frictions') section.")
    if len(containers) > 1 and "domains" in containers:
        raise CodebookValidationError(f"Conflicting codebook sections present: {containers}.")

    out: List[Tuple[str, Mapping[str, Any]]] = []
    for key in containers:
        block = data[key]
        if isinstance(block, list):
            for idx, item in enumerate(block):
                if not isinstance(item, Mapping):
                    raise CodebookValidationError(f"Domain entry #{idx + 1} in {key!r} must be a mapping.")
                dom_id = str(item.get("id") or "").strip()
                out.append((dom_id, item))
        elif isinstance(block, Mapping):
            for dom_id, item in block.items():
                if not isinstance(item, Mapping):
                    raise CodebookValidationError(f"Domain entry {dom_id!r} in {key!r} must be a mapping.")
                out.append((str(dom_id).strip(), item))
        else:
            raise CodebookValidationError(f"Section {key!r} must be a list or mapping.")
    return out


def _canonical_codebook_dict(project: str, version: str, domains: Tuple[TopicRuleV21, ...], framing: FramingSpec) -> Dict[str, Any]:
    dom_list = []
    for d in domains:
        entry: Dict[str, Any] = {
            "id": d.id,
            "name": d.name,
            "description": d.description,
            "match_mode": d.match_mode,
        }
        if d.include_examples:
            entry["include_when"] = list(d.include_examples)
        if d.exclude_examples:
            entry["exclude_when"] = list(d.exclude_examples)
        if d.roots_en:
            entry["roots_en"] = list(d.roots_en)
        if d.roots_es:
            entry["roots_es"] = list(d.roots_es)
        if d.context_fences:
            entry["context_fences"] = list(d.context_fences)
        if d.exclude_fences:
            entry["exclude_fences"] = list(d.exclude_fences)
        dom_list.append(entry)

    out: Dict[str, Any] = {
        "project": project,
        "version": version,
        "default_framing": framing.preset.value,
        "domains": dom_list,
    }
    if framing.preset == FramingPreset.CUSTOM:
        out["framing"] = {
            "preset": "custom",
            "prompt_anchor": framing.prompt_anchor,
            "labels": [{"label": x.label, "definition": x.definition} for x in framing.labels],
        }
    return out


def load_codebook(yaml_bytes: Union[bytes, str]) -> CodebookV21:
    """Parse and validate a YAML v1.0–v2.1 codebook into a frozen CodebookV21."""
    try:
        raw_str = yaml_bytes.decode("utf-8") if isinstance(yaml_bytes, (bytes, bytearray)) else str(yaml_bytes)
        data = yaml.safe_load(raw_str)
    except Exception as exc:
        raise CodebookValidationError(f"Failed to parse codebook YAML: {exc}") from exc

    if not isinstance(data, Mapping):
        raise CodebookValidationError("Codebook YAML root must be a mapping.")

    version = str(data.get("version") or "1.0").strip()
    if version not in SUPPORTED_VERSIONS:
        raise CodebookValidationError(
            f"Unsupported codebook version {version!r}. Supported versions: {sorted(SUPPORTED_VERSIONS)}."
        )

    project = str(data.get("project") or data.get("program_name") or data.get("name") or "Qualitative Study").strip()

    # Framing resolution
    raw_framing = data.get("framing")
    default_framing = data.get("default_framing")
    if isinstance(raw_framing, Mapping):
        if default_framing and str(default_framing).strip().lower() not in ("custom", str(raw_framing.get("preset", "")).strip().lower()):
            raise CodebookValidationError("Conflicting 'default_framing' and 'framing' block.")
        preset_name = str(raw_framing.get("preset") or "custom").strip().lower()
        if preset_name == "custom" or "labels" in raw_framing:
            framing = build_custom_framing(
                raw_framing.get("labels") or [],
                prompt_anchor=str(raw_framing.get("prompt_anchor") or raw_framing.get("tie_break") or ""),
            )
        else:
            framing = get_framing_preset(preset_name)
    elif default_framing is not None:
        framing = get_framing_preset(str(default_framing))
    else:
        framing = get_framing_preset(FramingPreset.STANCE)

    raw_domains = _extract_raw_domains(data)
    if not raw_domains:
        raise CodebookValidationError("Codebook contains zero domains.")

    rules: List[TopicRuleV21] = []
    seen_ids: set[str] = set()
    for dom_id, item in raw_domains:
        if not dom_id:
            raise CodebookValidationError("Every codebook domain must have a non-empty 'id'.")
        if dom_id in seen_ids:
            raise CodebookValidationError(f"Duplicate domain id in codebook: {dom_id!r}.")
        seen_ids.add(dom_id)

        name = str(item.get("name") or item.get("label") or dom_id).strip()
        # Preserve operational definition or description; fall back to name for legacy v1 codebooks
        desc = str(item.get("definition") or item.get("description") or name).strip()
        if not desc:
            desc = name

        roots_en = _str_tuple(item.get("roots_en") if "roots_en" in item else item.get("roots"))
        roots_es = _str_tuple(item.get("roots_es"))
        context_fences = _str_tuple(item.get("context_fences") if "context_fences" in item else item.get("fences"))
        exclude_fences = _str_tuple(item.get("exclude_fences"))
        include_examples = _str_tuple(item.get("include_when") if "include_when" in item else item.get("include_examples"))
        exclude_examples = _str_tuple(item.get("exclude_when") if "exclude_when" in item else item.get("exclude_examples"))

        match_mode = str(item.get("match_mode") or "prefix").strip().lower()
        if match_mode not in ("prefix", "exact"):
            raise CodebookValidationError(f"Invalid match_mode {match_mode!r} on domain {dom_id!r}.")

        rules.append(
            TopicRuleV21(
                id=dom_id,
                name=name,
                description=desc,
                roots_en=roots_en,
                roots_es=roots_es,
                context_fences=context_fences,
                exclude_fences=exclude_fences,
                include_examples=include_examples,
                exclude_examples=exclude_examples,
                match_mode=match_mode,
            )
        )

    domains_tuple = tuple(rules)
    canon = _canonical_codebook_dict(project, version, domains_tuple, framing)
    canon_sha = hashlib.sha256(
        json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return CodebookV21(
        project=project,
        version=version,
        domains=domains_tuple,
        framing=framing,
        canonical_sha256=canon_sha,
        raw_dict=canon,
    )


def dump_codebook_yaml(codebook: CodebookV21) -> str:
    """Serialize a CodebookV21 back to clean YAML preserving all AI & framing fields."""
    canon = _canonical_codebook_dict(codebook.project, codebook.version, codebook.domains, codebook.framing)
    return yaml.safe_dump(canon, sort_keys=False, allow_unicode=True)
