#!/usr/bin/env python3
"""汇总五条自动质检通过的审核稿，生成不可发布的独立终审交接包。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Mapping
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = Path(__file__).resolve().parent
for root in (PROJECT_ROOT, SCRIPTS_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from app.services.benchmark_five_topic_production import (  # noqa: E402
    ASR_VERSION,
    EXPECTED_CONTENT_IDS,
    FONT_BOLD,
    FONT_REGULAR,
    VIDEO_VERSION,
    approved_topic_inputs,
    assess_caption_timing,
    promote_validated_directory,
    safe_package_artifact,
    sha256_file,
    validate_production_batch,
)
from render_benchmark_five_topic_audio import validate_voice_pack  # noqa: E402
from render_benchmark_five_topic_videos import (  # noqa: E402
    parse_srt_cues,
    validate_video_pack,
)
from verify_benchmark_five_topic_asr import (  # noqa: E402
    ASR_RECEIPT_NAME,
    validate_asr_pack,
)


REVIEW_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-006-five-topic-medical-review-v01"
)
PRODUCTION_ROOT = REVIEW_ROOT.parent / "batch-007-five-topic-production-v01"
FINAL_REVIEW_ROOT = PRODUCTION_ROOT / "final-review-v01"
HANDOFF_FILES = frozenset({"batch-contact-sheet.png", "final-review-handoff-v1.json"})


class FinalReviewHandoffError(ValueError):
    """独立终审交接包生成或验证失败。"""


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FinalReviewHandoffError("终审交接单不是有效JSON") from exc
    if not isinstance(value, dict):
        raise FinalReviewHandoffError("终审交接单根节点必须是对象")
    return value


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.fspath(FONT_BOLD if bold else FONT_REGULAR), size=size)


def _build_contact_sheet(destination: Path, items: list[Mapping[str, Any]]) -> None:
    sheet = Image.new("RGB", (1080, 1180), "#173E3D")
    draw = ImageDraw.Draw(sheet)
    draw.text((48, 42), "HB20260829 · 五题原创2.5D终审总览", font=_font(34, bold=True), fill="#FFF7EB")
    draw.text((50, 92), "医学已审 · 自动QA已过 · 等待独立人工终审 · 不可发布", font=_font(19), fill="#BBD5C9")
    positions = ((0, 150), (540, 150), (0, 470), (540, 470), (270, 790))
    for item, (x, y) in zip(items, positions, strict=True):
        preview = safe_package_artifact(PRODUCTION_ROOT, str(item["preview_path"]))
        with Image.open(preview) as source:
            frame = source.convert("RGB").resize((540, 320), Image.Resampling.LANCZOS)
        sheet.paste(frame, (x, y))
        badge_draw = ImageDraw.Draw(sheet, "RGBA")
        badge_draw.rounded_rectangle((x + 12, y + 270, x + 240, y + 312), radius=12, fill=(16, 67, 68, 235))
        badge_draw.text((x + 28, y + 280), str(item["content_id"]), font=_font(16, bold=True), fill="#FFFFFF")
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, format="PNG", optimize=True)


def _collect_items() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for content_id in EXPECTED_CONTENT_IDS:
        topic_root = PRODUCTION_ROOT / "topics" / content_id
        approved = approved_topic_inputs(
            review_root=REVIEW_ROOT,
            output_root=PRODUCTION_ROOT,
            content_id=content_id,
        )
        voice = validate_voice_pack(content_id)
        video = validate_video_pack(content_id)
        asr = validate_asr_pack(content_id)
        storyboard_path = safe_package_artifact(
            topic_root / VIDEO_VERSION, "storyboard-v1.json"
        )
        asr_receipt_path = safe_package_artifact(
            topic_root / ASR_VERSION, ASR_RECEIPT_NAME
        )
        storyboard = _load_json(storyboard_path)
        subtitle_path = safe_package_artifact(
            topic_root / VIDEO_VERSION, "subtitles.srt"
        )
        actual_subtitle_cues = parse_srt_cues(subtitle_path)
        caption_timing = assess_caption_timing(
            actual_subtitle_cues,
            asr["segments"],
            duration_seconds=float(video["media"]["duration_seconds"]),
        )
        if (
            video["status"] != "automatic_qa_passed"
            or asr["status"] != "auxiliary_text_completeness_check_passed"
            or caption_timing["status"] != "caption_timing_check_passed"
        ):
            raise FinalReviewHandoffError(f"{content_id}尚未通过自动质检")
        items.append(
            {
                "content_id": content_id,
                "topic": approved["topic"],
                "script_sha256": approved["script_sha256"],
                "medical_approval_receipt_sha256": approved["approval_receipt_sha256"],
                "medical_reviewer": "胡秋生",
                "video_path": f"topics/{content_id}/{VIDEO_VERSION}/video.mp4",
                "video_sha256": video["media"]["sha256"],
                "video_bytes": video["media"]["bytes"],
                "duration_seconds": video["media"]["duration_seconds"],
                "preview_path": f"topics/{content_id}/{VIDEO_VERSION}/preview-critical.png",
                "preview_sha256": video["preview_sha256"],
                "subtitle_path": f"topics/{content_id}/{VIDEO_VERSION}/subtitles.srt",
                "subtitle_sha256": sha256_file(
                    subtitle_path
                ),
                "voice_sha256": voice["audio"]["wav_sha256"],
                "voice_receipt_sha256": sha256_file(
                    safe_package_artifact(
                        topic_root / "voice-v01", "voice-receipt-v1.json"
                    )
                ),
                "asr_sequence_similarity": asr["assessment"]["sequence_similarity"],
                "asr_receipt_sha256": sha256_file(asr_receipt_path),
                "caption_timing_assessment": caption_timing,
                "automatic_media_qa": "passed",
                "offline_asr_completeness": "passed",
                "human_listening": "pending",
                "human_visual_review": "pending",
            }
        )
    return items


def _quarantine_binding() -> dict[str, Any]:
    root = PRODUCTION_ROOT / ".quarantine"
    manifest_path = safe_package_artifact(root, "quarantine-manifest-v1.json")
    manifest = _load_json(manifest_path)
    items = manifest.get("items")
    if (
        manifest.get("schema") != "benchmark-five-topic-quarantine-manifest-v1"
        or manifest.get("status") != "excluded_failed_attempts"
        or manifest.get("distribution_capability_absent") is not True
        or not isinstance(items, list)
        or len(items) != 2
    ):
        raise FinalReviewHandoffError("失败尝试隔离清单无效")
    for item in items:
        if (
            not isinstance(item, Mapping)
            or item.get("content_id") not in {"HC20260829-003", "HC20260829-005"}
            or item.get("reason") != "duration_below_30_seconds"
            or item.get("excluded_from_handoff_and_publish") is not True
        ):
            raise FinalReviewHandoffError("失败尝试隔离条目无效")
        attempt_root = root / str(item["directory"])
        receipt = safe_package_artifact(attempt_root, "voice-receipt-v1.json")
        wav = safe_package_artifact(attempt_root, "voice.wav")
        if (
            sha256_file(receipt) != item.get("receipt_sha256")
            or sha256_file(wav) != item.get("wav_sha256")
        ):
            raise FinalReviewHandoffError("失败尝试隔离制品哈希不匹配")
    return {
        "manifest_path": ".quarantine/quarantine-manifest-v1.json",
        "manifest_sha256": sha256_file(manifest_path),
        "excluded_attempt_count": 2,
        "excluded_from_handoff_and_publish": True,
    }


def _superseded_binding() -> dict[str, Any]:
    root = PRODUCTION_ROOT / ".superseded"
    manifest_path = safe_package_artifact(root, "superseded-review-manifest-v1.json")
    manifest = _load_json(manifest_path)
    artifacts = manifest.get("artifacts")
    if (
        manifest.get("schema") != "benchmark-five-topic-superseded-review-manifest-v1"
        or manifest.get("status") != "superseded_not_for_review_or_publish"
        or manifest.get("reason")
        != "replaced_before_human_final_review_after_security_caption_asr_and_chart_hardening"
        or manifest.get("distribution_capability_absent") is not True
        or not isinstance(artifacts, list)
    ):
        raise FinalReviewHandoffError("已替代终审草稿清单无效")
    required_roots = {
        "final-review-v01-before-security-hardening",
        "final-review-v01-before-asr-segment-binding",
        "final-review-v01-before-chart-label-hardening",
        *(f"{content_id}-video-v01-before-caption-hardening" for content_id in EXPECTED_CONTENT_IDS),
        *(f"{content_id}-asr-v01-before-segment-binding" for content_id in EXPECTED_CONTENT_IDS),
        *(f"{content_id}-video-v02-before-chart-label-hardening" for content_id in EXPECTED_CONTENT_IDS),
    }
    recorded_roots = {
        Path(str(artifact.get("path", ""))).parts[0]
        for artifact in artifacts
        if isinstance(artifact, Mapping) and Path(str(artifact.get("path", ""))).parts
    }
    if not required_roots.issubset(recorded_roots):
        raise FinalReviewHandoffError("已替代终审草稿清单缺少历史版本")
    for artifact in artifacts:
        if not isinstance(artifact, Mapping):
            raise FinalReviewHandoffError("已替代终审草稿条目无效")
        candidate = safe_package_artifact(root, str(artifact.get("path", "")))
        if (
            candidate.stat().st_size != artifact.get("bytes")
            or sha256_file(candidate) != artifact.get("sha256")
        ):
            raise FinalReviewHandoffError("已替代终审草稿哈希不匹配")
    return {
        "manifest_path": ".superseded/superseded-review-manifest-v1.json",
        "manifest_sha256": sha256_file(manifest_path),
        "artifact_count": len(artifacts),
        "excluded_from_review_and_publish": True,
    }


def _expected_handoff(items: list[dict[str, Any]], contact_sheet_sha256: str) -> dict[str, Any]:
    return {
        "schema": "benchmark-five-topic-independent-final-review-handoff-v1",
        "batch_id": "HB20260829",
        "status": "independent_final_review_pending",
        "medical_review": {"status": "approved", "reviewer": "胡秋生"},
        "automatic_qa": "passed_for_all_five",
        "contact_sheet": {
            "path": "final-review-v01/batch-contact-sheet.png",
            "sha256": contact_sheet_sha256,
        },
        "quarantine": _quarantine_binding(),
        "superseded_review_drafts": _superseded_binding(),
        "items": items,
        "required_human_checks": [
            "逐条完整听完，检查读音、自然度、气口、重音和尾部静音",
            "检查开头2秒信息、中文字幕安全区、图表与口播一致性",
            "确认没有目标账号视频、原音轨、角色、封面或识别组合复用",
            "确认医学内容与已批准稿一致，无新增疗效承诺或个体诊断",
        ],
        "final_qa_reviewer": {
            "status": "pending",
            "role": "final_qa_reviewer",
            "must_differ_from_medical_reviewer": True,
            "external_signed_receipt_required_for_finalization": True,
        },
        "publish_ready": False,
        "publish_pack_created": False,
        "distribution_capability_absent": True,
    }


def validate_handoff(*, root_override: Path | None = None) -> dict[str, Any]:
    root = FINAL_REVIEW_ROOT if root_override is None else Path(root_override)
    if (
        not root.is_dir()
        or root.is_symlink()
        or {item.name for item in root.iterdir()} != HANDOFF_FILES
    ):
        raise FinalReviewHandoffError("终审交接包文件不完整")
    files = {filename: safe_package_artifact(root, filename) for filename in HANDOFF_FILES}
    items = _collect_items()
    contact = files["batch-contact-sheet.png"]
    expected = _expected_handoff(items, sha256_file(contact))
    actual = _load_json(files["final-review-handoff-v1.json"])
    if actual != expected:
        raise FinalReviewHandoffError("终审交接单与当前成品不一致")
    return actual


def build_handoff() -> dict[str, Any]:
    validate_production_batch(review_root=REVIEW_ROOT, output_root=PRODUCTION_ROOT)
    if FINAL_REVIEW_ROOT.exists():
        return validate_handoff()
    staging = PRODUCTION_ROOT / f".final-review-v01.staging-{uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        items = _collect_items()
        contact = staging / "batch-contact-sheet.png"
        _build_contact_sheet(contact, items)
        handoff = _expected_handoff(items, sha256_file(contact))
        _write_json(staging / "final-review-handoff-v1.json", handoff)
        return promote_validated_directory(
            staging=staging,
            destination=FINAL_REVIEW_ROOT,
            validate_staging=lambda candidate: validate_handoff(
                root_override=candidate
            ),
        )
    except BaseException:
        if (
            staging.exists()
            and staging.parent == PRODUCTION_ROOT
            and staging.name.startswith(".final-review-v01.staging-")
        ):
            shutil.rmtree(staging)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = validate_handoff() if args.verify_only else build_handoff()
    except (FinalReviewHandoffError, OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(
        json.dumps(
            {
                "status": result["status"],
                "batch_id": result["batch_id"],
                "item_count": len(result["items"]),
                "output": str(FINAL_REVIEW_ROOT.resolve()),
                "publish_ready": result["publish_ready"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
