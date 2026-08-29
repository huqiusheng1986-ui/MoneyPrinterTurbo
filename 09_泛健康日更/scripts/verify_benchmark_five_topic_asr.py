#!/usr/bin/env python3
"""用已绑定的本地 Whisper 模型辅助检查五条配音是否明显漏读或增读。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Mapping
from uuid import uuid4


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
    FiveTopicProductionError,
    VIDEO_VERSION,
    approved_topic_inputs,
    assess_asr_completeness,
    promote_validated_directory,
    safe_package_artifact,
    sha256_file,
    validate_production_batch,
)
from render_benchmark_five_topic_audio import (  # noqa: E402
    FiveTopicAudioError,
    validate_voice_pack,
)
from render_qwen3_round3_fullscript import (  # noqa: E402
    ASR_MODEL_ID,
    ASR_MODEL_REVISION,
    ASR_MODEL_ROOT,
    asr_model_file_receipts,
    current_asr_runtime_versions,
)


REVIEW_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-006-five-topic-medical-review-v01"
)
PRODUCTION_ROOT = REVIEW_ROOT.parent / "batch-007-five-topic-production-v01"
ASR_RECEIPT_NAME = "asr-receipt-v2.json"
ASR_TEXT_NAME = "recognized-text-v1.txt"
ASR_FILES = frozenset({ASR_RECEIPT_NAME, ASR_TEXT_NAME})
ASR_SCHEMA = "benchmark-five-topic-local-asr-v2"
ASR_INITIAL_PROMPT = "以下是简体中文健康知识口播。"
MACHINE_CHECK_BOUNDARY = {
    "checks": "辅助发现明显漏读、增读或内容错位。",
    "does_not_prove": "不证明中文读音、自然度、气口、音色稳定性或主观质量。",
    "human_listening_still_required": True,
}
EXPECTED_SEGMENTS_SHA256 = {
    "HC20260829-001": "4a317c71be5d1006d12dacfa7de8dcadb9fdfa6806640439f8b1d8031ba48a46",
    "HC20260829-002": "1ae694b36530a26c1025fda7d5893474263326d7dbf6626f15fd9429d4a32c32",
    "HC20260829-003": "f615e73c8f3f89eeb81245f399e4930795a7de633db5326d3f9be72a8e59dc42",
    "HC20260829-004": "c4cb3281f1774a08c94ab21283858184c1d9d27508be42e404b66699cef34596",
    "HC20260829-005": "357fe3fe48823291745aa41394cc7bcbe472032341f42e63e86ad1920be7d809",
}


class FiveTopicAsrError(ValueError):
    """五题本地ASR辅助完整性检查失败。"""


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FiveTopicAsrError(f"{label}不是有效JSON") from exc
    if not isinstance(value, dict):
        raise FiveTopicAsrError(f"{label}根节点必须是对象")
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _segments_sha256(segments: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        segments, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return _sha256_text(canonical)


def _validated_segments(
    receipt: Mapping[str, Any], *, recognized: str, duration_seconds: float
) -> list[dict[str, Any]]:
    raw_segments = receipt.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise FiveTopicAsrError("ASR分段必须是非空列表")
    segments: list[dict[str, Any]] = []
    previous_end = 0.0
    for index, raw in enumerate(raw_segments):
        if not isinstance(raw, Mapping):
            raise FiveTopicAsrError(f"ASR分段{index + 1}不是对象")
        text = raw.get("text")
        start = raw.get("start_seconds")
        end = raw.get("end_seconds")
        if not isinstance(text, str) or not text.strip():
            raise FiveTopicAsrError(f"ASR分段{index + 1}文字无效")
        if (
            isinstance(start, bool)
            or isinstance(end, bool)
            or not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
            or not math.isfinite(float(start))
            or not math.isfinite(float(end))
        ):
            raise FiveTopicAsrError(f"ASR分段{index + 1}时间无效")
        start_seconds = float(start)
        end_seconds = float(end)
        if (
            start_seconds < 0
            or start_seconds < previous_end
            or end_seconds <= start_seconds
            or end_seconds > duration_seconds
        ):
            raise FiveTopicAsrError(f"ASR分段{index + 1}时间越界或不单调")
        segment = {
            "start_seconds": round(start_seconds, 3),
            "end_seconds": round(end_seconds, 3),
            "text": text.strip(),
        }
        if segment != raw:
            raise FiveTopicAsrError(f"ASR分段{index + 1}不是规范格式")
        segments.append(segment)
        previous_end = end_seconds
    segment_text = "".join(str(segment["text"]) for segment in segments)
    if segment_text != recognized:
        raise FiveTopicAsrError("ASR分段文字与识别文本不一致")
    if receipt.get("segments_sha256") != _segments_sha256(segments):
        raise FiveTopicAsrError("ASR分段哈希绑定无效")
    content_id = receipt.get("content_id")
    if receipt.get("segments_sha256") != EXPECTED_SEGMENTS_SHA256.get(content_id):
        raise FiveTopicAsrError("ASR分段与本批次固定来源摘要不一致")
    return segments


def _asr_root(content_id: str) -> Path:
    return PRODUCTION_ROOT / "topics" / content_id / ASR_VERSION


def _status_update(content_id: str, state: str, next_action: str) -> None:
    path = PRODUCTION_ROOT / "batch-status-v1.json"
    status = _load_json(path, "生产批次状态")
    matches = [item for item in status.get("items", []) if item.get("content_id") == content_id]
    if len(matches) != 1:
        raise FiveTopicAsrError("生产状态没有唯一内容记录")
    matches[0]["state"] = state
    matches[0]["next_action"] = next_action
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        _write_json(temporary, status)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_asr_pack(content_id: str, *, root_override: Path | None = None) -> dict[str, Any]:
    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    voice = validate_voice_pack(content_id)
    root = _asr_root(content_id) if root_override is None else Path(root_override)
    if (
        not root.is_dir()
        or root.is_symlink()
        or {item.name for item in root.iterdir()} != ASR_FILES
    ):
        raise FiveTopicAsrError(f"{content_id} ASR回执包不完整")
    files = {filename: safe_package_artifact(root, filename) for filename in ASR_FILES}
    receipt = _load_json(files[ASR_RECEIPT_NAME], "ASR回执")
    recognized = files[ASR_TEXT_NAME].read_text(encoding="utf-8").rstrip("\n")
    assessment = assess_asr_completeness(approved["script"], recognized)
    duration_seconds = float(voice["audio"]["wav_media"]["duration_seconds"])
    _validated_segments(
        receipt, recognized=recognized, duration_seconds=duration_seconds
    )
    runtime = current_asr_runtime_versions()
    expected_model = {
        "id": ASR_MODEL_ID,
        "revision": ASR_MODEL_REVISION,
        "device": "cpu",
        "compute_type": "int8",
        "language": "zh",
        "initial_prompt_disclosed": ASR_INITIAL_PROMPT,
        "faster_whisper_version": runtime["faster-whisper"],
        "ctranslate2_version": runtime["ctranslate2"],
        "model_files": asr_model_file_receipts(),
    }
    if (
        receipt.get("schema") != ASR_SCHEMA
        or assessment["status"] != "auxiliary_text_completeness_check_passed"
        or receipt.get("status") != assessment["status"]
        or receipt.get("content_id") != content_id
        or receipt.get("script_sha256") != approved["script_sha256"]
        or receipt.get("source_audio_sha256") != voice["audio"]["wav_sha256"]
        or receipt.get("recognized_text_sha256") != _sha256_text(recognized)
        or receipt.get("assessment") != assessment
        or receipt.get("model") != expected_model
        or receipt.get("machine_check_boundary") != MACHINE_CHECK_BOUNDARY
        or receipt.get("distribution_capability_absent") is not True
    ):
        raise FiveTopicAsrError(f"{content_id} ASR回执绑定无效")
    return receipt


def _build_one(model: Any, content_id: str) -> dict[str, Any]:
    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    voice = validate_voice_pack(content_id)
    destination = _asr_root(content_id)
    if destination.exists():
        return validate_asr_pack(content_id)
    topic_root = destination.parent
    staging = topic_root / f".{ASR_VERSION}.staging-{uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        source = safe_package_artifact(topic_root / "voice-v01", "voice.wav")
        generated, _ = model.transcribe(
            str(source),
            language="zh",
            beam_size=5,
            vad_filter=True,
            initial_prompt=ASR_INITIAL_PROMPT,
        )
        duration_seconds = float(voice["audio"]["wav_media"]["duration_seconds"])
        segments = []
        previous_end = 0.0
        for generated_segment in generated:
            text = str(generated_segment.text).strip()
            start = max(previous_end, min(float(generated_segment.start), duration_seconds))
            end = min(float(generated_segment.end), duration_seconds)
            if not text or end <= start:
                continue
            segment = {
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "text": text,
            }
            segments.append(segment)
            previous_end = float(segment["end_seconds"])
        if not segments:
            raise FiveTopicAsrError(f"{content_id} ASR未产生有效分段")
        recognized = "".join(str(segment["text"]) for segment in segments)
        assessment = assess_asr_completeness(approved["script"], recognized)
        (staging / ASR_TEXT_NAME).write_text(
            recognized + "\n", encoding="utf-8", newline="\n"
        )
        runtime = current_asr_runtime_versions()
        receipt = {
            "schema": ASR_SCHEMA,
            "status": assessment["status"],
            "content_id": content_id,
            "script_sha256": approved["script_sha256"],
            "source_audio_sha256": voice["audio"]["wav_sha256"],
            "recognized_text_sha256": _sha256_text(recognized),
            "segments": segments,
            "segments_sha256": _segments_sha256(segments),
            "assessment": assessment,
            "model": {
                "id": ASR_MODEL_ID,
                "revision": ASR_MODEL_REVISION,
                "device": "cpu",
                "compute_type": "int8",
                "language": "zh",
                "initial_prompt_disclosed": ASR_INITIAL_PROMPT,
                "faster_whisper_version": runtime["faster-whisper"],
                "ctranslate2_version": runtime["ctranslate2"],
                "model_files": asr_model_file_receipts(),
            },
            "machine_check_boundary": MACHINE_CHECK_BOUNDARY,
            "distribution_capability_absent": True,
        }
        _write_json(staging / ASR_RECEIPT_NAME, receipt)
        if assessment["status"] != "auxiliary_text_completeness_check_passed":
            raise FiveTopicAsrError(f"{content_id} ASR辅助检查未通过，拒绝提交正式回执")
        return promote_validated_directory(
            staging=staging,
            destination=destination,
            validate_staging=lambda candidate: validate_asr_pack(
                content_id, root_override=candidate
            ),
            after_promote=lambda: _status_update(
                content_id, "automatic_qa_complete", "independent_human_review"
            ),
        )
    except BaseException:
        if (
            staging.exists()
            and staging.parent == topic_root
            and staging.name.startswith(f".{ASR_VERSION}.staging-")
        ):
            shutil.rmtree(staging)
        raise


def verify_available_asr(*, verify_only: bool = False) -> dict[str, Any]:
    validate_production_batch(review_root=REVIEW_ROOT, output_root=PRODUCTION_ROOT)
    available = [
        content_id
        for content_id in EXPECTED_CONTENT_IDS
        if (PRODUCTION_ROOT / "topics" / content_id / VIDEO_VERSION / "video.mp4").is_file()
    ]
    missing = [content_id for content_id in available if not _asr_root(content_id).exists()]
    model = None
    completed: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    try:
        if missing and not verify_only:
            current_asr_runtime_versions()
            asr_model_file_receipts()
            from faster_whisper import WhisperModel

            model = WhisperModel(
                str(ASR_MODEL_ROOT),
                device="cpu",
                compute_type="int8",
                local_files_only=True,
            )
        for content_id in available:
            try:
                if _asr_root(content_id).exists():
                    receipt = validate_asr_pack(content_id)
                elif verify_only:
                    continue
                else:
                    receipt = _build_one(model, content_id)
                passed = receipt["status"] == "auxiliary_text_completeness_check_passed"
                completed.append(
                    {
                        "content_id": content_id,
                        "status": receipt["status"],
                        "sequence_similarity": receipt["assessment"]["sequence_similarity"],
                    }
                )
            except (
                FiveTopicAsrError,
                FiveTopicAudioError,
                FiveTopicProductionError,
                OSError,
                RuntimeError,
                ValueError,
            ) as exc:
                failures.append({"content_id": content_id, "error": str(exc)})
                if not verify_only:
                    _status_update(content_id, "asr_failed", "review_voice_or_regenerate")
    finally:
        if model is not None:
            del model
    waiting = [content_id for content_id in EXPECTED_CONTENT_IDS if content_id not in available]
    return {
        "status": "asr_batch_complete" if len(completed) == 5 and not failures else "asr_batch_in_progress",
        "batch_id": "HB20260829",
        "completed": completed,
        "waiting": waiting,
        "failures": failures,
        "human_listening_still_required": True,
        "distribution_capability_absent": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = verify_available_asr(verify_only=args.verify_only)
    except (
        FiveTopicAsrError,
        FiveTopicAudioError,
        FiveTopicProductionError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
