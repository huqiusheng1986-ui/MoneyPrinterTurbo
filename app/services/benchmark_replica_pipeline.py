"""Fail-closed orchestration for benchmark-inspired health card review packs.

The production boundary is deliberate: pending medical evidence produces an
auditable review pack and no video.  Only a brief carrying explicit approved
medical-review receipts is delegated to the Task 4 renderer.  This module has
no publishing or upload capability.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from typing import Mapping
import uuid

from app.services.benchmark_card_renderer import DEFAULT_STYLE_PATH
from app.services.benchmark_rewrite import (
    RewriteBrief,
    RewriteValidationError,
    build_rewrite_brief,
    validate_originality,
)
from app.services.benchmark_topic_catalog import (
    BenchmarkCatalog,
    BenchmarkTopic,
    classify_benchmark_risk,
    rank_topics,
)
from app.services.wx_channel_benchmark_import import SanitizedBenchmarkImport


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TASK4_SCRIPT = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "build_benchmark_episode.py"
_PACK_SCHEMA = "benchmark-replica-review-pack-v1"
_ARTIFACT_FILES = (
    "selection-receipt-v1.json",
    "rewrite-brief-v1.json",
    "originality-receipt-v1.json",
    "medical-evidence-receipt-v1.json",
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


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        return source.catalog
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
) -> tuple[
    BenchmarkTopic,
    RewriteBrief,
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
        originality = validate_originality(brief, originality_inputs)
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
        return topic, brief, originality_inputs, failures, attempts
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
                else {
                    "receipt_id": evidence.medical_review_receipt.receipt_id,
                    "reviewer": evidence.medical_review_receipt.reviewer,
                    "reviewed_at": evidence.medical_review_receipt.reviewed_at.isoformat(),
                },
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
                else {
                    "receipt_id": evidence.medical_review_receipt.receipt_id,
                    "reviewer": evidence.medical_review_receipt.reviewer,
                    "reviewed_at": evidence.medical_review_receipt.reviewed_at.isoformat(),
                },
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
    if path.is_symlink() or not path.is_file():
        raise PipelineError("已有审阅包校验失败")
    return path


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
    pack_path = destination / "review-pack-v1.json"
    pack = _load_json(pack_path, "已有审阅包")
    if (
        pack.get("schema") != _PACK_SCHEMA
        or pack.get("request_sha256") != request_sha256
        or pack.get("automatic_publishing") is not False
        or pack.get("publication_capability") != "not_implemented"
        or pack.get("status")
        not in {"pending_human_review", "draft_ready_for_human_review"}
    ):
        raise PipelineError("已有审阅包校验失败")
    artifacts = pack.get("artifacts")
    if not isinstance(artifacts, list):
        raise PipelineError("已有审阅包校验失败")
    listed: set[str] = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict) or set(artifact) != {
            "path",
            "sha256",
            "bytes",
        }:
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
        if path.is_file() and path != pack_path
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
        if (
            not isinstance(summary, dict)
            or summary.get("path") != required_path
            or summary.get("sha256") != manifest["sha256"]
            or summary.get("bytes") != manifest["bytes"]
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
    if (
        pack.get("status") != expected_status
        or pack.get("failures") != expected_failures
        or pack.get("originality_receipt", {}).get("approved")
        != expected_originality["approved"]
        or pack.get("medical_evidence_receipt", {}).get("status")
        != expected_medical["status"]
    ):
        raise PipelineError("已有审阅包校验失败")
    if expected_status == "pending_human_review" and (
        pack.get("draft") is not None or pack.get("render_receipt") is not None
    ):
        raise PipelineError("已有审阅包校验失败")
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
        from datetime import datetime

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
    topic, brief, benchmark_texts, failures, attempts = _select_brief(
        catalog, authoring_by_topic, preferred_abstract_topic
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
    originality = validate_originality(brief, benchmark_texts)
    originality_document = {
        "schema": "benchmark-originality-receipt-v1",
        "checked_by": "codex-originality-precheck",
        "approved": originality.approved,
        "reasons": list(originality.reasons),
        "benchmark_text_count": len(benchmark_texts),
    }
    medical_receipt = _medical_evidence_receipt(brief)
    if destination.exists():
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
        draft = pack.get("draft")
        draft_path = (
            None
            if not isinstance(draft, dict)
            else _safe_artifact_path(destination, draft.get("path"))
        )
        failures = tuple(pack.get("failures", ()))
        return PipelineResult(
            status=status,
            output_dir=destination,
            review_pack_path=destination / "review-pack-v1.json",
            selected_topic=topic,
            failures=failures,
            draft_path=draft_path,
        )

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

        status = "pending_human_review"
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
        _write_json(
            staging / "review-pack-v1.json",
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
                "review_pack_self_hash": "excluded_to_avoid_recursive_hash",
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
        os.replace(staging, destination)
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
