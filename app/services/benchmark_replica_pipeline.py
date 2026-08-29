"""Fail-closed orchestration for benchmark-inspired health card review packs.

The production boundary is deliberate: pending medical evidence produces an
auditable review pack and no video.  Only a brief carrying explicit approved
medical-review receipts is delegated to the Task 4 renderer.  This module has
no publishing or upload capability.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from typing import Mapping
import uuid

from app.services.benchmark_card_renderer import DEFAULT_STYLE_PATH
from app.services.benchmark_rewrite import (
    ORIGINALITY_NGRAM_SIZE,
    RewriteBrief,
    RewriteValidationError,
    build_rewrite_brief,
    compute_review_subject_sha256,
    medical_review_receipt_payload,
    validate_originality,
)
from app.services.benchmark_topic_catalog import (
    BenchmarkCatalog,
    BenchmarkTopic,
    classify_benchmark_risk,
    rank_topics,
)
from app.services.wx_channel_benchmark_import import (
    SanitizedBenchmarkImport,
    WxChannelImportError,
    validate_sanitized_benchmark_import,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TASK4_SCRIPT = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "build_benchmark_episode.py"
_PACK_SCHEMA = "benchmark-replica-review-pack-v1"
_PACK_MANIFEST_SCHEMA = "benchmark-review-pack-detached-manifest-v1"
_PACK_PATH = "review-pack-v1.json"
_PACK_MANIFEST_PATH = "review-pack-manifest-v1.json"
_PACK_FIELDS = frozenset(
    {
        "schema",
        "status",
        "request_sha256",
        "selected_topic",
        "public_title",
        "card_count",
        "automatic_publishing",
        "publication_capability",
        "failures",
        "originality_receipt",
        "medical_evidence_receipt",
        "render_receipt",
        "draft",
        "artifacts",
        "review_tasks",
        "transition_history",
        "review_lifecycle",
    }
)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_ARTIFACT_FIELDS = frozenset({"path", "sha256", "bytes"})
_TOPIC_FIELDS = frozenset(
    {
        "title",
        "duration",
        "duration_seconds",
        "public_metric",
        "abstract_topic",
        "source_label",
        "observed_at",
        "risk_flags",
    }
)
_PRIOR_PACK_PATH = "prior-state/review-pack-v1.json"
_PRIOR_MANIFEST_PATH = "prior-state/review-pack-manifest-v1.json"
_TRANSITION_PATH = "transition-history-v1.json"
_ARTIFACT_FILES = (
    "selection-receipt-v1.json",
    "rewrite-brief-v1.json",
    "originality-receipt-v1.json",
    "medical-evidence-receipt-v1.json",
)
_PRIOR_CANONICAL_PATHS = tuple(
    (path, f"prior-state/{path}") for path in _ARTIFACT_FILES
)
_UPGRADE_HISTORY_PATHS = frozenset(
    {
        _TRANSITION_PATH,
        _PRIOR_PACK_PATH,
        _PRIOR_MANIFEST_PATH,
        *(prior_path for _, prior_path in _PRIOR_CANONICAL_PATHS),
    }
)


class PipelineError(ValueError):
    """Raised when orchestration cannot safely create or resume an output."""


@dataclass(frozen=True, slots=True)
class PipelineResult:
    status: str
    output_dir: Path
    review_pack_path: Path
    selected_topic: BenchmarkTopic
    failures: tuple[Mapping[str, str], ...]
    draft_path: Path | None


@dataclass(frozen=True, slots=True)
class _PendingUpgrade:
    transition_document: dict[str, object]
    prior_pack_bytes: bytes
    prior_manifest_bytes: bytes
    prior_canonical_bytes: tuple[tuple[str, bytes], ...]


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_int(value: object, *, minimum: int = 0) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= minimum


def _is_number(value: object, *, minimum: float = 0) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value >= minimum
    )


def _is_nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_artifact_summary(value: object, *, extra: frozenset[str] = frozenset()) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == _ARTIFACT_FIELDS | extra
        and _is_nonempty_text(value.get("path"))
        and _is_sha256(value.get("sha256"))
        and _is_int(value.get("bytes"))
    )


def _is_topic_summary(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != _TOPIC_FIELDS:
        return False
    risk_flags = value.get("risk_flags")
    if not isinstance(risk_flags, list) or not all(
        _is_nonempty_text(item) for item in risk_flags
    ):
        return False
    try:
        observed = datetime.fromisoformat(
            str(value.get("observed_at")).replace("Z", "+00:00")
        )
    except ValueError:
        return False
    return (
        all(
            _is_nonempty_text(value.get(field))
            for field in (
                "title",
                "duration",
                "abstract_topic",
                "source_label",
                "observed_at",
            )
        )
        and observed.tzinfo is not None
        and observed.utcoffset() is not None
        and _is_int(value.get("duration_seconds"), minimum=1)
        and _is_number(value.get("public_metric"))
    )


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise PipelineError("编排输入必须可序列化为JSON") from error


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(payload, output, ensure_ascii=False, sort_keys=True, indent=2)
        output.write("\n")


def _write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(payload)


def _topic_payload(topic: BenchmarkTopic) -> dict[str, object]:
    return {
        "title": topic.title,
        "duration": topic.duration,
        "duration_seconds": topic.duration_seconds,
        "public_metric": topic.public_metric,
        "abstract_topic": topic.abstract_topic,
        "source_label": topic.source_label,
        "observed_at": topic.observed_at.isoformat(),
        "risk_flags": list(topic.risk_flags),
    }


def _catalog_from_source(
    source: BenchmarkCatalog | SanitizedBenchmarkImport,
) -> BenchmarkCatalog:
    if isinstance(source, BenchmarkCatalog):
        return source
    if isinstance(source, SanitizedBenchmarkImport):
        try:
            return validate_sanitized_benchmark_import(source).catalog
        except WxChannelImportError as error:
            raise PipelineError(f"脱敏wx_channel导入校验失败: {error}") from None
    raise PipelineError("必须提供已验证的主题目录或脱敏wx_channel导入")


def _source_payload(
    source: BenchmarkCatalog | SanitizedBenchmarkImport,
) -> dict[str, object]:
    catalog = _catalog_from_source(source)
    payload: dict[str, object] = {
        "kind": "sanitized_wx_import"
        if isinstance(source, SanitizedBenchmarkImport)
        else "benchmark_catalog",
        "catalog_schema": catalog.schema,
        "topics": [_topic_payload(topic) for topic in catalog.topics],
    }
    if isinstance(source, SanitizedBenchmarkImport):
        payload["sanitized_import"] = source.to_dict()
    return payload


def _source_comparison_hashes(
    source: BenchmarkCatalog | SanitizedBenchmarkImport,
) -> dict[str, tuple[str, ...]]:
    if not isinstance(source, SanitizedBenchmarkImport):
        return {}
    return {
        record.abstract_topic: record.source_comparison_text_sha256s
        for record in source.records
    }


def _optional_input(path: str | Path | None) -> object:
    if path is None:
        return None
    candidate = Path(path).resolve(strict=False)
    return {
        "path": str(candidate),
        "sha256": _sha256_file(candidate) if candidate.is_file() else "missing",
    }


def _request_sha256(
    *,
    source: BenchmarkCatalog | SanitizedBenchmarkImport,
    authoring_by_topic: Mapping[str, Mapping[str, object]],
    preferred_abstract_topic: str | None,
    voice_path: str | Path | None,
    voice_receipt: str | Path | None,
    bgm_path: str | Path | None,
    bgm_receipt: str | Path | None,
    style_path: str | Path,
    fps: int,
) -> str:
    payload = {
        "schema": "benchmark-replica-request-v1",
        "source": _source_payload(source),
        "authoring_by_topic": authoring_by_topic,
        "preferred_abstract_topic": preferred_abstract_topic,
        "voice": _optional_input(voice_path),
        "voice_receipt": _optional_input(voice_receipt),
        "bgm": _optional_input(bgm_path),
        "bgm_receipt": _optional_input(bgm_receipt),
        "style": _optional_input(style_path),
        "fps": fps,
        "automatic_publishing": False,
    }
    return _sha256_bytes(_canonical_json(payload))


def _candidate_topics(
    catalog: BenchmarkCatalog, preferred_abstract_topic: str | None
) -> tuple[BenchmarkTopic, ...]:
    safe = rank_topics(catalog)
    if preferred_abstract_topic is None:
        return safe
    preferred = tuple(
        topic for topic in safe if topic.abstract_topic == preferred_abstract_topic
    )
    if not preferred:
        raise PipelineError("指定主题不存在或被医学红线排除")
    return preferred


def _select_brief(
    catalog: BenchmarkCatalog,
    authoring_by_topic: Mapping[str, Mapping[str, object]],
    preferred_abstract_topic: str | None,
    comparison_hashes_by_topic: Mapping[str, tuple[str, ...]],
) -> tuple[
    BenchmarkTopic,
    RewriteBrief,
    tuple[str, ...],
    tuple[str, ...],
    list[dict[str, str]],
    list[dict[str, str]],
]:
    if not isinstance(authoring_by_topic, Mapping):
        raise PipelineError("主题稿件集合必须是映射")
    failures: list[dict[str, str]] = []
    attempts: list[dict[str, str]] = []
    for topic in _candidate_topics(catalog, preferred_abstract_topic):
        authoring = authoring_by_topic.get(topic.abstract_topic)
        if not isinstance(authoring, Mapping):
            failure = {
                "abstract_topic": topic.abstract_topic,
                "stage": "authoring_lookup",
                "error": "缺少该主题的原创稿件与证据",
            }
            failures.append(failure)
            attempts.append({**failure, "status": "failed"})
            continue
        if set(authoring) != {"evidence", "cards", "benchmark_texts"}:
            failure = {
                "abstract_topic": topic.abstract_topic,
                "stage": "authoring_validation",
                "error": "主题稿件字段不完整",
            }
            failures.append(failure)
            attempts.append({**failure, "status": "failed"})
            continue
        try:
            brief = build_rewrite_brief(
                topic, authoring["evidence"], authoring["cards"]
            )
        except (RewriteValidationError, TypeError, ValueError, AttributeError) as error:
            failure = {
                "abstract_topic": topic.abstract_topic,
                "stage": "rewrite_validation",
                "error": str(error),
            }
            failures.append(failure)
            attempts.append({**failure, "status": "failed"})
            continue

        benchmark_texts = authoring["benchmark_texts"]
        if not isinstance(benchmark_texts, (list, tuple)):
            originality_texts: tuple[str, ...] = ()
        else:
            originality_texts = tuple(benchmark_texts)
        originality_inputs = tuple(dict.fromkeys((topic.title, *originality_texts)))
        source_hashes = comparison_hashes_by_topic.get(topic.abstract_topic, ())
        originality = validate_originality(
            brief,
            originality_inputs,
            normalized_source_12gram_sha256s=source_hashes,
        )
        if not originality.approved:
            failure = {
                "abstract_topic": topic.abstract_topic,
                "stage": "originality_validation",
                "error": ", ".join(originality.reasons),
            }
            failures.append(failure)
            attempts.append({**failure, "status": "failed"})
            continue
        attempts.append(
            {
                "abstract_topic": topic.abstract_topic,
                "stage": "selection",
                "status": "selected",
            }
        )
        return topic, brief, originality_inputs, source_hashes, failures, attempts
    raise PipelineError(
        "没有可进入审阅包的安全主题: "
        + ("; ".join(item["error"] for item in failures) or "目录中没有安全主题")
    )


def _brief_payload(brief: RewriteBrief) -> dict[str, object]:
    return {
        "schema": "benchmark-rewrite-brief-render-input-v1",
        "topic": _topic_payload(brief.topic),
        "public_title": brief.public_title,
        "target_duration_seconds": brief.target_duration_seconds,
        "evidence": [
            {
                "title": evidence.title,
                "publisher": evidence.publisher,
                "url": evidence.url,
                "published_at": evidence.published_at,
                "source_snapshot": evidence.source_snapshot,
                "source_snapshot_hash": evidence.source_snapshot_hash,
                "verification_status": "verified",
                "checked_by": evidence.checked_by,
                "checked_at": evidence.checked_at.isoformat(),
                "supporting_passages": list(evidence.supporting_passages),
                "human_medical_review_required": evidence.human_medical_review_required,
                "medical_review_status": evidence.medical_review_status,
                "medical_review_receipt": None
                if evidence.medical_review_receipt is None
                else medical_review_receipt_payload(evidence.medical_review_receipt),
                "source_kind": evidence.source_kind,
            }
            for evidence in brief.evidence
        ],
        "items": [
            {
                "claim": card.claim,
                "evidence_index": card.evidence_index,
                "supporting_passage": card.supporting_passage,
            }
            for card in brief.cards
        ],
    }


def _brief_from_document(value: Mapping[str, object]) -> RewriteBrief:
    expected_fields = {
        "schema",
        "topic",
        "public_title",
        "target_duration_seconds",
        "evidence",
        "items",
    }
    topic_fields = {
        "title",
        "duration",
        "duration_seconds",
        "public_metric",
        "abstract_topic",
        "source_label",
        "observed_at",
        "risk_flags",
    }
    if (
        set(value) != expected_fields
        or value.get("schema") != "benchmark-rewrite-brief-render-input-v1"
        or not isinstance(value.get("topic"), Mapping)
        or set(value["topic"]) != topic_fields
    ):
        raise PipelineError("已有审阅包校验失败")
    topic_value = value["topic"]
    try:
        observed_at = datetime.fromisoformat(
            str(topic_value["observed_at"]).replace("Z", "+00:00")
        )
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("timezone")
        risk_flags = topic_value["risk_flags"]
        if not isinstance(risk_flags, list):
            raise TypeError("risk_flags")
        topic = BenchmarkTopic(
            title=topic_value["title"],
            duration=topic_value["duration"],
            duration_seconds=topic_value["duration_seconds"],
            public_metric=topic_value["public_metric"],
            abstract_topic=topic_value["abstract_topic"],
            source_label=topic_value["source_label"],
            observed_at=observed_at,
            risk_flags=tuple(risk_flags),
        )
        return build_rewrite_brief(
            topic,
            value["evidence"],
            {
                "public_title": value["public_title"],
                "target_duration_seconds": value["target_duration_seconds"],
                "items": value["items"],
            },
        )
    except (KeyError, TypeError, ValueError, RewriteValidationError) as error:
        raise PipelineError(f"已有审阅包校验失败: {error}") from None


def _medical_evidence_receipt(brief: RewriteBrief) -> dict[str, object]:
    approved = all(
        evidence.medical_review_status == "approved"
        and evidence.medical_review_receipt is not None
        for evidence in brief.evidence
    )
    return {
        "schema": "benchmark-medical-evidence-receipt-v1",
        "status": "approved" if approved else "pending_human_review",
        "checked_by": "codex-evidence-precheck",
        "review_subject_sha256": compute_review_subject_sha256(brief),
        "medical_review_status": "approved" if approved else "pending",
        "human_medical_review_required": True,
        "sources": [
            {
                "evidence_index": index,
                "title": evidence.title,
                "publisher": evidence.publisher,
                "url": evidence.url,
                "published_at": evidence.published_at,
                "source_snapshot_sha256": evidence.source_snapshot_hash,
                "checked_by": evidence.checked_by,
                "checked_at": evidence.checked_at.isoformat(),
                "medical_review_status": evidence.medical_review_status,
                "medical_review_receipt": None
                if evidence.medical_review_receipt is None
                else medical_review_receipt_payload(evidence.medical_review_receipt),
            }
            for index, evidence in enumerate(brief.evidence)
        ],
        "claim_bindings": [
            {
                "card_sequence": sequence,
                "claim_sha256": _sha256_bytes(card.claim.encode("utf-8")),
                "evidence_index": card.evidence_index,
                "source_snapshot_sha256": brief.evidence[
                    card.evidence_index
                ].source_snapshot_hash,
                "supporting_passage_sha256": _sha256_bytes(
                    card.supporting_passage.encode("utf-8")
                ),
            }
            for sequence, card in enumerate(brief.cards, start=1)
        ],
    }


def _medical_approval_anchors(
    medical_receipt: Mapping[str, object],
) -> tuple[str, str] | None:
    """Return one consistent upgrade anchor pair, or ``None`` for fresh approval."""
    if medical_receipt.get("medical_review_status") != "approved":
        return None
    sources = medical_receipt.get("sources")
    if not isinstance(sources, list) or not sources:
        raise PipelineError("医学审批锚点校验失败")
    anchors: set[tuple[str | None, str | None]] = set()
    for source in sources:
        if not isinstance(source, Mapping):
            raise PipelineError("医学审批锚点校验失败")
        receipt = source.get("medical_review_receipt")
        if not isinstance(receipt, Mapping):
            raise PipelineError("医学审批锚点校验失败")
        anchors.add(
            (
                receipt.get("prior_pending_request_sha256"),
                receipt.get("prior_pending_review_pack_sha256"),
            )
        )
    if len(anchors) != 1:
        raise PipelineError("医学审批锚点校验失败")
    request_anchor, pack_anchor = anchors.pop()
    if request_anchor is None and pack_anchor is None:
        return None
    if not _is_sha256(request_anchor) or not _is_sha256(pack_anchor):
        raise PipelineError("医学审批锚点校验失败")
    return request_anchor, pack_anchor


def _artifact(path: Path, root: Path) -> dict[str, object]:
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": _sha256_file(path),
        "bytes": path.stat().st_size,
    }


def _render_with_task4(
    *,
    brief_path: Path,
    render_dir: Path,
    style_path: str | Path,
    voice_path: str | Path | None,
    voice_receipt: str | Path | None,
    bgm_path: str | Path | None,
    bgm_receipt: str | Path | None,
    fps: int,
) -> None:
    command = [
        sys.executable,
        str(TASK4_SCRIPT),
        "--brief",
        str(brief_path),
        "--output",
        str(render_dir),
        "--style",
        str(style_path),
        "--fps",
        str(fps),
    ]
    for flag, value in (
        ("--voice", voice_path),
        ("--voice-receipt", voice_receipt),
        ("--bgm", bgm_path),
        ("--bgm-receipt", bgm_receipt),
    ):
        if value is not None:
            command.extend((flag, str(value)))
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stdout.strip() or completed.stderr.strip() or "unknown error"
        raise PipelineError(f"Task 4渲染失败: {detail}")


def _safe_remove_staging(staging: Path, destination: Path) -> None:
    if not staging.exists():
        return
    resolved = staging.resolve()
    parent = destination.parent.resolve()
    if resolved.parent != parent or not resolved.name.startswith(
        f".{destination.name}.pipeline-staging-"
    ):
        raise PipelineError("拒绝清理未验证的流水线暂存目录")
    shutil.rmtree(resolved)


def _load_json(path: Path, label: str) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise PipelineError(f"{label}校验失败") from error
    if not isinstance(value, dict):
        raise PipelineError(f"{label}校验失败")
    return value


def _safe_artifact_path(root: Path, relative: object) -> Path:
    if not isinstance(relative, str):
        raise PipelineError("已有审阅包校验失败")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise PipelineError("已有审阅包校验失败")
    path = root.joinpath(*pure.parts)
    current = path
    while True:
        if current.is_symlink() or _is_reparse_point(current):
            raise PipelineError("已有审阅包校验失败")
        if current == root:
            break
        if current.parent == current:
            raise PipelineError("已有审阅包校验失败")
        current = current.parent
    try:
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        resolved_path.relative_to(resolved_root)
    except (OSError, ValueError):
        raise PipelineError("已有审阅包校验失败") from None
    if not resolved_path.is_file():
        raise PipelineError("已有审阅包校验失败")
    return resolved_path


def _is_reparse_point(path: Path) -> bool:
    try:
        attributes = getattr(
            path.stat(follow_symlinks=False), "st_file_attributes", None
        )
    except OSError:
        return False
    return attributes is not None and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _verify_prior_upgrade_state(
    destination: Path,
    *,
    current_pack: Mapping[str, object],
    artifact_by_path: Mapping[str, Mapping[str, object]],
    transition: Mapping[str, object],
    expected_medical: Mapping[str, object],
) -> None:
    transition_fields = {
        "sequence",
        "from_status",
        "to_status",
        "prior_request_sha256",
        "approved_request_sha256",
        "prior_review_pack_path",
        "prior_review_pack_sha256",
        "prior_review_pack_bytes",
        "prior_review_pack_manifest_path",
        "prior_review_pack_manifest_sha256",
        "prior_review_pack_manifest_bytes",
        "prior_canonical_artifacts",
        "review_subject_sha256",
    }
    prior_canonical_artifacts = transition.get("prior_canonical_artifacts")
    expected_prior_paths = [path for _, path in _PRIOR_CANONICAL_PATHS]
    if (
        set(transition) != transition_fields
        or transition.get("sequence") != 1
        or transition.get("from_status") != "pending_human_review"
        or transition.get("to_status") != "draft_ready_for_human_review"
        or transition.get("approved_request_sha256")
        != current_pack.get("request_sha256")
        or transition.get("review_subject_sha256")
        != expected_medical.get("review_subject_sha256")
        or transition.get("prior_review_pack_path") != _PRIOR_PACK_PATH
        or transition.get("prior_review_pack_manifest_path") != _PRIOR_MANIFEST_PATH
        or not all(
            _is_sha256(transition.get(field))
            for field in (
                "prior_request_sha256",
                "approved_request_sha256",
                "prior_review_pack_sha256",
                "prior_review_pack_manifest_sha256",
                "review_subject_sha256",
            )
        )
        or not _is_int(transition.get("prior_review_pack_bytes"))
        or not _is_int(transition.get("prior_review_pack_manifest_bytes"))
        or not isinstance(prior_canonical_artifacts, list)
        or len(prior_canonical_artifacts) != len(_PRIOR_CANONICAL_PATHS)
        or any(not _is_artifact_summary(item) for item in prior_canonical_artifacts)
        or [item.get("path") for item in prior_canonical_artifacts]
        != expected_prior_paths
    ):
        raise PipelineError("已有审阅包校验失败")

    prior_pack_artifact = artifact_by_path.get(_PRIOR_PACK_PATH)
    prior_manifest_artifact = artifact_by_path.get(_PRIOR_MANIFEST_PATH)
    if prior_pack_artifact is None or prior_manifest_artifact is None:
        raise PipelineError("已有审阅包校验失败")
    prior_pack_path = _safe_artifact_path(destination, _PRIOR_PACK_PATH)
    prior_manifest_path = _safe_artifact_path(destination, _PRIOR_MANIFEST_PATH)
    if (
        transition.get("prior_review_pack_sha256") != prior_pack_artifact.get("sha256")
        or transition.get("prior_review_pack_bytes") != prior_pack_artifact.get("bytes")
        or transition.get("prior_review_pack_manifest_sha256")
        != prior_manifest_artifact.get("sha256")
        or transition.get("prior_review_pack_manifest_bytes")
        != prior_manifest_artifact.get("bytes")
    ):
        raise PipelineError("已有审阅包校验失败")

    approval_anchors = _medical_approval_anchors(expected_medical)
    if approval_anchors != (
        transition.get("prior_request_sha256"),
        transition.get("prior_review_pack_sha256"),
    ):
        raise PipelineError("已有审阅包审批锚点校验失败")

    prior_manifest = _load_json(prior_manifest_path, "历史pending独立封签")
    if (
        set(prior_manifest)
        != {
            "schema",
            "review_pack_path",
            "review_pack_sha256",
            "review_pack_bytes",
        }
        or prior_manifest.get("schema") != _PACK_MANIFEST_SCHEMA
        or prior_manifest.get("review_pack_path") != _PACK_PATH
        or prior_manifest.get("review_pack_sha256") != _sha256_file(prior_pack_path)
        or prior_manifest.get("review_pack_bytes") != prior_pack_path.stat().st_size
    ):
        raise PipelineError("已有审阅包校验失败")
    if approval_anchors[1] != prior_manifest.get("review_pack_sha256"):
        raise PipelineError("已有审阅包审批锚点校验失败")

    prior_pack = _load_json(prior_pack_path, "历史pending审阅包")
    prior_artifacts = prior_pack.get("artifacts")
    prior_originality = prior_pack.get("originality_receipt")
    prior_medical = prior_pack.get("medical_evidence_receipt")
    if (
        set(prior_pack) != _PACK_FIELDS
        or prior_pack.get("schema") != _PACK_SCHEMA
        or prior_pack.get("status") != "pending_human_review"
        or prior_pack.get("review_lifecycle") != "pending_created"
        or prior_pack.get("request_sha256") != transition.get("prior_request_sha256")
        or not _is_sha256(prior_pack.get("request_sha256"))
        or prior_pack.get("selected_topic") != current_pack.get("selected_topic")
        or prior_pack.get("public_title") != current_pack.get("public_title")
        or prior_pack.get("card_count") != current_pack.get("card_count")
        or prior_pack.get("failures") != current_pack.get("failures")
        or prior_pack.get("automatic_publishing") is not False
        or prior_pack.get("publication_capability") != "not_implemented"
        or prior_pack.get("draft") is not None
        or prior_pack.get("render_receipt") is not None
        or prior_pack.get("transition_history") is not None
        or prior_pack.get("review_tasks")
        != [
            "human_medical_review",
            "rights_and_originality_review",
            "manual_publish_decision_outside_this_pipeline",
        ]
        or not _is_artifact_summary(prior_originality, extra=frozenset({"approved"}))
        or not isinstance(prior_originality.get("approved"), bool)
        or not _is_artifact_summary(prior_medical, extra=frozenset({"status"}))
        or prior_medical.get("status") != "pending_human_review"
        or not isinstance(prior_artifacts, list)
        or any(not _is_artifact_summary(item) for item in prior_artifacts)
        or {item["path"] for item in prior_artifacts} != set(_ARTIFACT_FILES)
    ):
        raise PipelineError("已有审阅包校验失败")

    prior_artifact_by_path = {item["path"]: item for item in prior_artifacts}
    if (
        len(prior_artifacts) != len(_ARTIFACT_FILES)
        or prior_originality
        != {
            **prior_artifact_by_path["originality-receipt-v1.json"],
            "approved": True,
        }
        or prior_medical
        != {
            **prior_artifact_by_path["medical-evidence-receipt-v1.json"],
            "status": "pending_human_review",
        }
    ):
        raise PipelineError("已有审阅包校验失败")

    for (source_path, prior_path), transition_artifact in zip(
        _PRIOR_CANONICAL_PATHS,
        prior_canonical_artifacts,
        strict=True,
    ):
        prior_pack_artifact = prior_artifact_by_path[source_path]
        expected_prior_artifact = {
            "path": prior_path,
            "sha256": prior_pack_artifact["sha256"],
            "bytes": prior_pack_artifact["bytes"],
        }
        if (
            transition_artifact != expected_prior_artifact
            or artifact_by_path.get(prior_path) != expected_prior_artifact
        ):
            raise PipelineError("已有审阅包校验失败")
        _load_json(
            _safe_artifact_path(destination, prior_path),
            f"历史pending工件 {source_path}",
        )


def _verify_existing(
    destination: Path,
    request_sha256: str,
    *,
    expected_selection: Mapping[str, object],
    expected_brief: Mapping[str, object],
    expected_originality: Mapping[str, object],
    expected_medical: Mapping[str, object],
    expected_failures: list[dict[str, str]],
) -> tuple[dict[str, object], BenchmarkTopic]:
    pack_path = destination / _PACK_PATH
    manifest = _load_json(destination / _PACK_MANIFEST_PATH, "已有审阅包")
    if (
        set(manifest)
        != {
            "schema",
            "review_pack_path",
            "review_pack_sha256",
            "review_pack_bytes",
        }
        or manifest.get("schema") != _PACK_MANIFEST_SCHEMA
        or manifest.get("review_pack_path") != _PACK_PATH
        or manifest.get("review_pack_sha256") != _sha256_file(pack_path)
        or manifest.get("review_pack_bytes") != pack_path.stat().st_size
    ):
        raise PipelineError("已有审阅包校验失败")
    pack = _load_json(pack_path, "已有审阅包")
    failures_value = pack.get("failures")
    if (
        set(pack) != _PACK_FIELDS
        or pack.get("schema") != _PACK_SCHEMA
        or pack.get("request_sha256") != request_sha256
        or not _is_sha256(pack.get("request_sha256"))
        or not _is_topic_summary(pack.get("selected_topic"))
        or not _is_nonempty_text(pack.get("public_title"))
        or not _is_int(pack.get("card_count"), minimum=1)
        or pack.get("automatic_publishing") is not False
        or pack.get("publication_capability") != "not_implemented"
        or pack.get("status")
        not in {"pending_human_review", "draft_ready_for_human_review"}
        or pack.get("review_lifecycle")
        not in {"pending_created", "fresh_approved", "pending_upgrade"}
        or not isinstance(failures_value, list)
        or any(
            not isinstance(item, dict)
            or set(item) != {"abstract_topic", "stage", "error"}
            or not all(_is_nonempty_text(value) for value in item.values())
            for item in failures_value
        )
    ):
        raise PipelineError("已有审阅包校验失败")
    artifacts = pack.get("artifacts")
    if not isinstance(artifacts, list):
        raise PipelineError("已有审阅包校验失败")
    listed: set[str] = set()
    for artifact in artifacts:
        if not _is_artifact_summary(artifact):
            raise PipelineError("已有审阅包校验失败")
        path = _safe_artifact_path(destination, artifact["path"])
        relative = path.relative_to(destination).as_posix()
        if relative in listed:
            raise PipelineError("已有审阅包校验失败")
        listed.add(relative)
        if (
            artifact["sha256"] != _sha256_file(path)
            or artifact["bytes"] != path.stat().st_size
        ):
            raise PipelineError("已有审阅包校验失败")
    actual = {
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.is_file() and path not in {pack_path, destination / _PACK_MANIFEST_PATH}
    }
    if listed != actual or not set(_ARTIFACT_FILES).issubset(listed):
        raise PipelineError("已有审阅包校验失败")
    artifact_by_path = {
        artifact["path"]: artifact
        for artifact in artifacts
        if isinstance(artifact["path"], str)
    }
    for summary_key, required_path in (
        ("originality_receipt", "originality-receipt-v1.json"),
        ("medical_evidence_receipt", "medical-evidence-receipt-v1.json"),
    ):
        summary = pack.get(summary_key)
        manifest = artifact_by_path[required_path]
        extra_fields = (
            frozenset({"approved"})
            if summary_key == "originality_receipt"
            else frozenset({"status"})
        )
        if (
            not _is_artifact_summary(summary, extra=extra_fields)
            or summary.get("path") != required_path
            or summary.get("sha256") != manifest["sha256"]
            or summary.get("bytes") != manifest["bytes"]
            or (
                summary_key == "originality_receipt"
                and not isinstance(summary.get("approved"), bool)
            )
            or (
                summary_key == "medical_evidence_receipt"
                and summary.get("status") not in {"pending_human_review", "approved"}
            )
        ):
            raise PipelineError("已有审阅包校验失败")
    canonical_documents = (
        ("selection-receipt-v1.json", expected_selection),
        ("rewrite-brief-v1.json", expected_brief),
        ("originality-receipt-v1.json", expected_originality),
        ("medical-evidence-receipt-v1.json", expected_medical),
    )
    for relative, expected in canonical_documents:
        if _load_json(destination / relative, "已有审阅包") != expected:
            raise PipelineError("已有审阅包校验失败")
    expected_status = (
        "draft_ready_for_human_review"
        if expected_medical["medical_review_status"] == "approved"
        else "pending_human_review"
    )
    expected_review_tasks = [
        "human_medical_review"
        if expected_status == "pending_human_review"
        else "final_editorial_review",
        "rights_and_originality_review",
        "manual_publish_decision_outside_this_pipeline",
    ]
    if (
        pack.get("status") != expected_status
        or pack.get("failures") != expected_failures
        or pack.get("originality_receipt", {}).get("approved")
        != expected_originality["approved"]
        or pack.get("medical_evidence_receipt", {}).get("status")
        != expected_medical["status"]
        or pack.get("review_tasks") != expected_review_tasks
    ):
        raise PipelineError("已有审阅包校验失败")
    if expected_status == "pending_human_review" and (
        pack.get("review_lifecycle") != "pending_created"
        or pack.get("draft") is not None
        or pack.get("render_receipt") is not None
        or pack.get("transition_history") is not None
        or listed != set(_ARTIFACT_FILES)
    ):
        raise PipelineError("已有审阅包校验失败")
    if expected_status == "draft_ready_for_human_review":
        lifecycle = pack.get("review_lifecycle")
        approval_anchors = _medical_approval_anchors(expected_medical)
        if lifecycle not in {"fresh_approved", "pending_upgrade"}:
            raise PipelineError("已有审阅包校验失败")
        draft_artifact = artifact_by_path.get("render/draft.mp4")
        task4_artifact = artifact_by_path.get("render/render-receipt-v1.json")
        if draft_artifact is None or task4_artifact is None:
            raise PipelineError("已有审阅包校验失败")
        render_summary = pack.get("render_receipt")
        draft_summary = pack.get("draft")
        if (
            not _is_artifact_summary(render_summary)
            or render_summary != task4_artifact
            or not _is_artifact_summary(
                draft_summary,
                extra=frozenset({"width", "height", "duration_seconds", "fps"}),
            )
            or not _is_int(draft_summary.get("width"), minimum=1)
            or not _is_int(draft_summary.get("height"), minimum=1)
            or not _is_number(draft_summary.get("duration_seconds"), minimum=0.001)
            or not _is_number(draft_summary.get("fps"), minimum=0.001)
        ):
            raise PipelineError("已有审阅包校验失败")
        task4_path = _safe_artifact_path(destination, "render/render-receipt-v1.json")
        task4_receipt = _load_json(task4_path, "Task 4渲染回执")
        task4_draft = task4_receipt.get("draft")
        if (
            task4_receipt.get("schema") != "benchmark-card-render-receipt-v1"
            or task4_receipt.get("status") != "render_complete"
            or not isinstance(task4_draft, dict)
        ):
            raise PipelineError("已有审阅包校验失败")
        expected_draft = {
            **draft_artifact,
            "width": task4_draft.get("width"),
            "height": task4_draft.get("height"),
            "duration_seconds": task4_draft.get("duration_seconds"),
            "fps": task4_draft.get("fps"),
        }
        if (
            draft_summary != expected_draft
            or task4_draft.get("file") != "draft.mp4"
            or task4_draft.get("sha256") != draft_artifact["sha256"]
            or task4_draft.get("bytes") != draft_artifact["bytes"]
        ):
            raise PipelineError("已有审阅包校验失败")
        transition_summary = pack.get("transition_history")
        prior_or_history_paths = {
            path
            for path in listed
            if path == _TRANSITION_PATH or path.startswith("prior-state/")
        }
        if lifecycle == "fresh_approved":
            if (
                approval_anchors is not None
                or transition_summary is not None
                or prior_or_history_paths
            ):
                raise PipelineError("已有审阅包校验失败")
        else:
            if approval_anchors is None or prior_or_history_paths != (
                _UPGRADE_HISTORY_PATHS
            ):
                raise PipelineError("已有审阅包校验失败")
            transition_artifact = artifact_by_path.get(_TRANSITION_PATH)
            if (
                transition_artifact is None
                or not _is_artifact_summary(
                    transition_summary, extra=frozenset({"transition_count"})
                )
                or not _is_int(transition_summary.get("transition_count"), minimum=1)
                or transition_summary.get("transition_count") != 1
            ):
                raise PipelineError("已有审阅包校验失败")
            transition_document = _load_json(
                _safe_artifact_path(destination, _TRANSITION_PATH),
                "审阅转换历史",
            )
            transitions = transition_document.get("transitions")
            if (
                set(transition_document) != {"schema", "transitions"}
                or transition_document.get("schema")
                != "benchmark-review-transition-history-v1"
                or not isinstance(transitions, list)
                or len(transitions) != 1
                or transition_summary
                != {**transition_artifact, "transition_count": len(transitions)}
            ):
                raise PipelineError("已有审阅包校验失败")
            transition = transitions[0]
            if not isinstance(transition, dict):
                raise PipelineError("已有审阅包校验失败")
            _verify_prior_upgrade_state(
                destination,
                current_pack=pack,
                artifact_by_path=artifact_by_path,
                transition=transition,
                expected_medical=expected_medical,
            )
    if pack["status"] == "pending_human_review" and any(
        path.suffix.casefold() == ".mp4" for path in destination.rglob("*")
    ):
        raise PipelineError("已有审阅包校验失败")
    topic_value = pack.get("selected_topic")
    if not isinstance(topic_value, dict):
        raise PipelineError("已有审阅包校验失败")
    brief_value = _load_json(destination / "rewrite-brief-v1.json", "已有审阅包")
    brief_items = brief_value.get("items")
    if (
        not isinstance(brief_items, list)
        or pack.get("public_title") != brief_value.get("public_title")
        or pack.get("card_count") != len(brief_items)
        or topic_value != brief_value.get("topic")
    ):
        raise PipelineError("已有审阅包校验失败")
    try:
        observed_at = datetime.fromisoformat(
            str(topic_value["observed_at"]).replace("Z", "+00:00")
        )
        topic = BenchmarkTopic(
            title=topic_value["title"],
            duration=topic_value["duration"],
            duration_seconds=topic_value["duration_seconds"],
            public_metric=topic_value["public_metric"],
            abstract_topic=topic_value["abstract_topic"],
            source_label=topic_value["source_label"],
            observed_at=observed_at,
            risk_flags=tuple(topic_value["risk_flags"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise PipelineError("已有审阅包校验失败") from error
    return pack, topic


def _verify_pending_for_transition(
    destination: Path,
    *,
    incoming_selection: Mapping[str, object],
    incoming_originality: Mapping[str, object],
    incoming_medical: Mapping[str, object],
    approved_request_sha256: str,
) -> _PendingUpgrade:
    approval_anchors = _medical_approval_anchors(incoming_medical)
    if approval_anchors is None:
        raise PipelineError("pending升级必须提供原审阅包的双审批锚点")
    pack_preview = _load_json(destination / _PACK_PATH, "已有审阅包")
    if pack_preview.get("status") != "pending_human_review":
        raise PipelineError("只有完整的pending审阅包可以升级")
    stored_selection = _load_json(
        destination / "selection-receipt-v1.json", "已有审阅包"
    )
    stored_brief_document = _load_json(
        destination / "rewrite-brief-v1.json", "已有审阅包"
    )
    stored_originality = _load_json(
        destination / "originality-receipt-v1.json", "已有审阅包"
    )
    stored_medical = _load_json(
        destination / "medical-evidence-receipt-v1.json", "已有审阅包"
    )
    stored_failures = pack_preview.get("failures")
    if not isinstance(stored_failures, list) or any(
        not isinstance(item, dict) for item in stored_failures
    ):
        raise PipelineError("已有审阅包校验失败")
    verified_pack, _ = _verify_existing(
        destination,
        pack_preview.get("request_sha256"),
        expected_selection=stored_selection,
        expected_brief=stored_brief_document,
        expected_originality=stored_originality,
        expected_medical=stored_medical,
        expected_failures=stored_failures,
    )
    stored_brief = _brief_from_document(stored_brief_document)
    stored_subject = compute_review_subject_sha256(stored_brief)
    if (
        stored_medical.get("review_subject_sha256") != stored_subject
        or incoming_medical.get("medical_review_status") != "approved"
        or incoming_medical.get("review_subject_sha256") != stored_subject
        or incoming_selection != stored_selection
    ):
        raise PipelineError("医学审批回执未绑定原pending审阅主体")
    originality_keys = {
        "normalized_comparison_text_sha256s",
        "algorithm",
        "algorithm_version",
        "thresholds",
        "benchmark_text_count",
        "source_fingerprint_check",
    }
    if any(
        incoming_originality.get(key) != stored_originality.get(key)
        for key in originality_keys
    ):
        raise PipelineError("批准稿与原pending原创比较主体不一致")
    prior_pack_bytes = (destination / _PACK_PATH).read_bytes()
    prior_manifest_bytes = (destination / _PACK_MANIFEST_PATH).read_bytes()
    try:
        prior_manifest = json.loads(prior_manifest_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PipelineError("已有审阅包校验失败") from None
    prior_pack_sha256 = _sha256_bytes(prior_pack_bytes)
    if (
        approval_anchors != (verified_pack["request_sha256"], prior_pack_sha256)
        or not isinstance(prior_manifest, dict)
        or prior_manifest.get("review_pack_sha256") != prior_pack_sha256
        or prior_manifest.get("review_pack_bytes") != len(prior_pack_bytes)
    ):
        raise PipelineError("医学审批锚点未绑定原pending审阅包")

    verified_artifacts = {item["path"]: item for item in verified_pack["artifacts"]}
    prior_canonical_bytes: list[tuple[str, bytes]] = []
    prior_canonical_artifacts: list[dict[str, object]] = []
    for source_path, prior_path in _PRIOR_CANONICAL_PATHS:
        payload = (destination / source_path).read_bytes()
        prior_artifact = verified_artifacts[source_path]
        if prior_artifact["sha256"] != _sha256_bytes(payload) or prior_artifact[
            "bytes"
        ] != len(payload):
            raise PipelineError("已有审阅包校验失败")
        prior_canonical_bytes.append((prior_path, payload))
        prior_canonical_artifacts.append(
            {
                "path": prior_path,
                "sha256": prior_artifact["sha256"],
                "bytes": prior_artifact["bytes"],
            }
        )
    transition_document = {
        "schema": "benchmark-review-transition-history-v1",
        "transitions": [
            {
                "sequence": 1,
                "from_status": "pending_human_review",
                "to_status": "draft_ready_for_human_review",
                "prior_request_sha256": verified_pack["request_sha256"],
                "approved_request_sha256": approved_request_sha256,
                "prior_review_pack_path": _PRIOR_PACK_PATH,
                "prior_review_pack_sha256": prior_pack_sha256,
                "prior_review_pack_bytes": len(prior_pack_bytes),
                "prior_review_pack_manifest_path": _PRIOR_MANIFEST_PATH,
                "prior_review_pack_manifest_sha256": _sha256_bytes(
                    prior_manifest_bytes
                ),
                "prior_review_pack_manifest_bytes": len(prior_manifest_bytes),
                "prior_canonical_artifacts": prior_canonical_artifacts,
                "review_subject_sha256": stored_subject,
            }
        ],
    }
    return _PendingUpgrade(
        transition_document=transition_document,
        prior_pack_bytes=prior_pack_bytes,
        prior_manifest_bytes=prior_manifest_bytes,
        prior_canonical_bytes=tuple(prior_canonical_bytes),
    )


def _atomic_upgrade(staging: Path, destination: Path) -> None:
    parent = destination.parent.resolve()
    if staging.resolve().parent != parent or destination.resolve().parent != parent:
        raise PipelineError("拒绝升级未验证的输出目录")
    backup = parent / f".{destination.name}.pending-backup-{uuid.uuid4().hex}"
    os.replace(destination, backup)
    try:
        os.replace(staging, destination)
    except BaseException:
        os.replace(backup, destination)
        raise
    try:
        shutil.rmtree(backup)
    except OSError:
        pass


def run_benchmark_replica_pipeline(
    *,
    source: BenchmarkCatalog | SanitizedBenchmarkImport,
    authoring_by_topic: Mapping[str, Mapping[str, object]],
    output_dir: str | Path,
    preferred_abstract_topic: str | None = None,
    voice_path: str | Path | None = None,
    voice_receipt: str | Path | None = None,
    bgm_path: str | Path | None = None,
    bgm_receipt: str | Path | None = None,
    style_path: str | Path = DEFAULT_STYLE_PATH,
    fps: int = 24,
) -> PipelineResult:
    """Build or safely resume one review-only benchmark replica item."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise PipelineError("fps必须为正整数")
    catalog = _catalog_from_source(source)
    destination = Path(output_dir).resolve()
    request_sha256 = _request_sha256(
        source=source,
        authoring_by_topic=authoring_by_topic,
        preferred_abstract_topic=preferred_abstract_topic,
        voice_path=voice_path,
        voice_receipt=voice_receipt,
        bgm_path=bgm_path,
        bgm_receipt=bgm_receipt,
        style_path=style_path,
        fps=fps,
    )
    topic, brief, benchmark_texts, source_comparison_hashes, failures, attempts = (
        _select_brief(
            catalog,
            authoring_by_topic,
            preferred_abstract_topic,
            _source_comparison_hashes(source),
        )
    )
    red_exclusions = [
        {
            "abstract_topic": item.abstract_topic,
            "risk_flags": list(
                classify_benchmark_risk(item.title, item.abstract_topic)
            ),
        }
        for item in catalog.topics
        if classify_benchmark_risk(item.title, item.abstract_topic)
    ]
    selection_document = {
        "schema": "benchmark-topic-selection-receipt-v1",
        "selection_policy": "highest_public_metric_safe_first"
        if preferred_abstract_topic is None
        else "explicit_preferred_safe_topic",
        "preferred_abstract_topic": preferred_abstract_topic,
        "selected_topic": _topic_payload(topic),
        "excluded_red_topics": red_exclusions,
        "attempts": attempts,
    }
    brief_document = _brief_payload(brief)
    originality = validate_originality(
        brief,
        benchmark_texts,
        normalized_source_12gram_sha256s=source_comparison_hashes,
    )
    originality_document = {
        "schema": "benchmark-originality-receipt-v1",
        "checked_by": "codex-originality-precheck",
        "approved": originality.approved,
        "reasons": list(originality.reasons),
        "benchmark_text_count": len(originality.normalized_comparison_text_sha256s),
        "canonical_rewrite_brief_sha256": originality.canonical_rewrite_brief_sha256,
        "normalized_comparison_text_sha256s": list(
            originality.normalized_comparison_text_sha256s
        ),
        "algorithm": originality.algorithm,
        "algorithm_version": originality.algorithm_version,
        "thresholds": {
            "normalized_title_overlap": originality.normalized_title_overlap_threshold,
            "long_common_substring": originality.long_common_substring_threshold,
        },
        "source_fingerprint_check": {
            "ngram_size": ORIGINALITY_NGRAM_SIZE,
            "fingerprint_count": originality.source_fingerprint_count,
            "fingerprint_set_sha256": originality.source_fingerprint_set_sha256,
            "matched_sha256s": list(originality.matched_source_fingerprint_sha256s),
        },
    }
    medical_receipt = _medical_evidence_receipt(brief)
    approval_anchors = _medical_approval_anchors(medical_receipt)
    transition_document: dict[str, object] | None = None
    upgrade: _PendingUpgrade | None = None
    if destination.exists():
        pack_preview = _load_json(destination / _PACK_PATH, "已有审阅包")
        if pack_preview.get("request_sha256") != request_sha256:
            if (
                pack_preview.get("status") == "pending_human_review"
                and medical_receipt["medical_review_status"] == "approved"
            ):
                upgrade = _verify_pending_for_transition(
                    destination,
                    incoming_selection=selection_document,
                    incoming_originality=originality_document,
                    incoming_medical=medical_receipt,
                    approved_request_sha256=request_sha256,
                )
                transition_document = upgrade.transition_document
            else:
                raise PipelineError("已有审阅包校验失败")
        else:
            pack, topic = _verify_existing(
                destination,
                request_sha256,
                expected_selection=selection_document,
                expected_brief=brief_document,
                expected_originality=originality_document,
                expected_medical=medical_receipt,
                expected_failures=failures,
            )
            if medical_receipt["medical_review_status"] == "approved":
                _render_with_task4(
                    brief_path=destination / "rewrite-brief-v1.json",
                    render_dir=destination / "render",
                    style_path=style_path,
                    voice_path=voice_path,
                    voice_receipt=voice_receipt,
                    bgm_path=bgm_path,
                    bgm_receipt=bgm_receipt,
                    fps=fps,
                )
            status = f"already_{pack['status']}"
            draft_path = (
                None
                if pack["status"] == "pending_human_review"
                else _safe_artifact_path(destination, "render/draft.mp4")
            )
            failures = tuple(pack.get("failures", ()))
            return PipelineResult(
                status=status,
                output_dir=destination,
                review_pack_path=destination / _PACK_PATH,
                selected_topic=topic,
                failures=failures,
                draft_path=draft_path,
            )
    elif approval_anchors is not None:
        raise PipelineError("pending升级审批锚点不能用于fresh批准输出")

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / (
        f".{destination.name}.pipeline-staging-{uuid.uuid4().hex}"
    )
    staging.mkdir()
    try:
        _write_json(
            staging / "selection-receipt-v1.json",
            selection_document,
        )
        _write_json(staging / "rewrite-brief-v1.json", brief_document)
        _write_json(
            staging / "originality-receipt-v1.json",
            originality_document,
        )
        _write_json(staging / "medical-evidence-receipt-v1.json", medical_receipt)
        if upgrade is not None:
            _write_bytes(staging / _PRIOR_PACK_PATH, upgrade.prior_pack_bytes)
            _write_bytes(staging / _PRIOR_MANIFEST_PATH, upgrade.prior_manifest_bytes)
            for prior_path, payload in upgrade.prior_canonical_bytes:
                _write_bytes(staging / prior_path, payload)
            _write_json(staging / _TRANSITION_PATH, transition_document)

        status = "pending_human_review"
        review_lifecycle = "pending_created"
        render_receipt: dict[str, object] | None = None
        draft: dict[str, object] | None = None
        if medical_receipt["medical_review_status"] == "approved":
            render_dir = staging / "render"
            _render_with_task4(
                brief_path=staging / "rewrite-brief-v1.json",
                render_dir=render_dir,
                style_path=style_path,
                voice_path=voice_path,
                voice_receipt=voice_receipt,
                bgm_path=bgm_path,
                bgm_receipt=bgm_receipt,
                fps=fps,
            )
            task4_receipt_path = render_dir / "render-receipt-v1.json"
            task4_receipt = _load_json(task4_receipt_path, "Task 4渲染回执")
            if task4_receipt.get("status") != "render_complete":
                raise PipelineError("Task 4未生成完整草稿")
            draft_path = render_dir / "draft.mp4"
            if not draft_path.is_file():
                raise PipelineError("Task 4未生成完整草稿")
            render_receipt = _artifact(task4_receipt_path, staging)
            draft = {
                **_artifact(draft_path, staging),
                "width": task4_receipt["draft"]["width"],
                "height": task4_receipt["draft"]["height"],
                "duration_seconds": task4_receipt["draft"]["duration_seconds"],
                "fps": task4_receipt["draft"]["fps"],
            }
            status = "draft_ready_for_human_review"
            review_lifecycle = (
                "pending_upgrade" if upgrade is not None else "fresh_approved"
            )

        artifacts = [
            _artifact(path, staging)
            for path in sorted(
                (path for path in staging.rglob("*") if path.is_file()),
                key=lambda path: path.relative_to(staging).as_posix(),
            )
        ]
        artifact_by_path = {item["path"]: item for item in artifacts}
        originality_ref = artifact_by_path["originality-receipt-v1.json"]
        evidence_ref = artifact_by_path["medical-evidence-receipt-v1.json"]
        transition_ref = (
            None
            if transition_document is None
            else {
                **artifact_by_path["transition-history-v1.json"],
                "transition_count": len(transition_document["transitions"]),
            }
        )
        _write_json(
            staging / _PACK_PATH,
            {
                "schema": _PACK_SCHEMA,
                "status": status,
                "request_sha256": request_sha256,
                "selected_topic": _topic_payload(topic),
                "public_title": brief.public_title,
                "card_count": len(brief.cards),
                "automatic_publishing": False,
                "publication_capability": "not_implemented",
                "failures": failures,
                "originality_receipt": {
                    **originality_ref,
                    "approved": originality.approved,
                },
                "medical_evidence_receipt": {
                    **evidence_ref,
                    "status": medical_receipt["status"],
                },
                "render_receipt": render_receipt,
                "draft": draft,
                "artifacts": artifacts,
                "review_tasks": [
                    "human_medical_review"
                    if status == "pending_human_review"
                    else "final_editorial_review",
                    "rights_and_originality_review",
                    "manual_publish_decision_outside_this_pipeline",
                ],
                "transition_history": transition_ref,
                "review_lifecycle": review_lifecycle,
            },
        )
        review_pack_path = staging / _PACK_PATH
        _write_json(
            staging / _PACK_MANIFEST_PATH,
            {
                "schema": _PACK_MANIFEST_SCHEMA,
                "review_pack_path": _PACK_PATH,
                "review_pack_sha256": _sha256_file(review_pack_path),
                "review_pack_bytes": review_pack_path.stat().st_size,
            },
        )
        _verify_existing(
            staging,
            request_sha256,
            expected_selection=selection_document,
            expected_brief=brief_document,
            expected_originality=originality_document,
            expected_medical=medical_receipt,
            expected_failures=failures,
        )
        if transition_document is None:
            os.replace(staging, destination)
        else:
            _atomic_upgrade(staging, destination)
    except BaseException:
        _safe_remove_staging(staging, destination)
        raise

    draft_path = None if draft is None else destination / str(draft["path"])
    return PipelineResult(
        status=status,
        output_dir=destination,
        review_pack_path=destination / "review-pack-v1.json",
        selected_topic=topic,
        failures=tuple(failures),
        draft_path=draft_path,
    )
