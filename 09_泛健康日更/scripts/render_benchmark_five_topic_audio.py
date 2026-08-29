#!/usr/bin/env python3
"""用人工盲选试听-02的原创Qwen3 VoiceDesign方向批量生成五条本地配音。"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Mapping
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
    AI_DISCLOSURE,
    EXPECTED_CONTENT_IDS,
    FiveTopicProductionError,
    approved_topic_inputs,
    promote_validated_directory,
    safe_package_artifact,
    sha256_file,
    validate_production_batch,
)
from app.services.qwen3_round2_audition import (  # noqa: E402
    _probe_audio,
    protected_sample_binding,
)
from render_qwen3_round3_fullscript import (  # noqa: E402
    DEFAULT_OUTPUT as SELECTED_FULLSCRIPT_ROOT,
    MODEL_ROOT,
    SEED,
    VOICE_DESIGN_MODEL_DIR,
    VOICE_DESIGN_MODEL_ID,
    VOICE_DIRECTION,
    _configure_cache,
    _load_model,
    _loudnorm_stats,
    _normalize as _base_normalize,
    _save_raw,
    generation_options,
    reject_reparse_points,
    resolve_selected_candidate,
    validate_fullscript_pack,
)


REVIEW_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-006-five-topic-medical-review-v01"
)
PRODUCTION_ROOT = REVIEW_ROOT.parent / "batch-007-five-topic-production-v01"
MODEL_RECEIPT_NAME = "voice-model-receipt-v1.json"
VOICE_FILES = frozenset(
    {
        "AI-披露.txt",
        "raw.wav",
        "script-v1.txt",
        "voice-receipt-v1.json",
        "voice.mp3",
        "voice.wav",
    }
)
MINIMUM_FINAL_DURATION_SECONDS = 30.1


class FiveTopicAudioError(ValueError):
    """五题配音生成或完整性验证失败。"""


def minimum_end_padding_seconds(duration_seconds: float) -> float:
    """仅计算末尾静音补齐量；不对人声做拉伸或变速。"""
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(float(duration_seconds))
        or duration_seconds <= 0
    ):
        raise FiveTopicAudioError("原始配音时长无效")
    return round(max(0.0, MINIMUM_FINAL_DURATION_SECONDS - float(duration_seconds)), 3)


def _normalize_with_minimum_duration(
    raw_path: Path, wav_path: Path, mp3_path: Path
) -> dict[str, float | bool | str]:
    raw_duration = float(_probe_audio(raw_path)["duration_seconds"])
    padding = minimum_end_padding_seconds(raw_duration)
    normalization_source = raw_path
    padded = raw_path.with_name(f".{raw_path.stem}.end-padded.wav")
    try:
        if padding > 0:
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise FiveTopicAudioError("FFmpeg不可用，无法安全补齐配音末尾")
            completed = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    os.fspath(raw_path),
                    "-af",
                    f"apad=whole_dur={MINIMUM_FINAL_DURATION_SECONDS:.3f}",
                    "-t",
                    f"{MINIMUM_FINAL_DURATION_SECONDS:.3f}",
                    "-map_metadata",
                    "-1",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s24le",
                    os.fspath(padded),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0:
                raise FiveTopicAudioError(
                    f"配音末尾静音补齐失败: {completed.stderr.strip()[-1000:]}"
                )
            normalization_source = padded
        result = dict(_base_normalize(normalization_source, wav_path, mp3_path))
        result.update(
            {
                "original_duration_seconds": raw_duration,
                "end_padding_seconds": padding,
                "padding_method": "append_silence_only",
                "audio_time_stretching_used": False,
            }
        )
        return result
    finally:
        padded.unlink(missing_ok=True)


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FiveTopicAudioError(f"{label}不是有效JSON") from exc
    if not isinstance(value, dict):
        raise FiveTopicAudioError(f"{label}根节点必须是对象")
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _selection_provenance() -> dict[str, Any]:
    selected = validate_fullscript_pack(SELECTED_FULLSCRIPT_ROOT)
    selection = resolve_selected_candidate(SELECTED_FULLSCRIPT_ROOT.parent / "qwen3-round2")
    manifest_path = SELECTED_FULLSCRIPT_ROOT / "manifest-v1.json"
    manifest = _load_json(manifest_path, "已选整稿声音清单")
    model = manifest.get("model")
    if (
        selected.get("selected_blind_label") != "试听-02"
        or selection.get("blind_label") != "试听-02"
        or not isinstance(model, Mapping)
        or model.get("id") != VOICE_DESIGN_MODEL_ID
        or model.get("generation_method") != "generate_voice_design"
        or model.get("license") != "Apache-2.0"
        or manifest.get("source", {}).get("direction") != VOICE_DIRECTION
    ):
        raise FiveTopicAudioError("已选试听-02声音来源绑定无效")
    return {
        "selected_blind_label": "试听-02",
        "selected_candidate_id": selection["candidate_id"],
        "selection_was_blind": True,
        "voice_design_is_original": True,
        "model_id": VOICE_DESIGN_MODEL_ID,
        "model_revision": model["revision"],
        "model_license": "Apache-2.0",
        "generation_method": "generate_voice_design",
        "direction": VOICE_DIRECTION,
        "direction_sha256": hashlib.sha256(VOICE_DIRECTION.encode("utf-8")).hexdigest(),
        "selected_fullscript_manifest_sha256": sha256_file(manifest_path),
        "selected_fullscript_wav_sha256": sha256_file(
            SELECTED_FULLSCRIPT_ROOT / "selected-02-fullscript.wav"
        ),
        "selection_receipt_sha256": selection["round2_review_receipt_sha256"],
        "policy": {
            "paid_cloud_calls": False,
            "network_audio_transfer": False,
            "reference_audio_used": False,
            "target_account_voice_copied_or_cloned": False,
        },
        "distribution_capability_absent": True,
    }


def _model_receipt_path() -> Path:
    return PRODUCTION_ROOT / MODEL_RECEIPT_NAME


def _ensure_model_receipt(
    provenance: Mapping[str, Any], *, allow_create: bool = True
) -> None:
    path = _model_receipt_path()
    if path.exists():
        if _load_json(path, "声音模型来源") != dict(provenance):
            raise FiveTopicAudioError("已有声音模型来源记录不匹配")
        return
    if not allow_create:
        raise FiveTopicAudioError("缺少声音模型来源记录")
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        _write_json(temporary, provenance)
        if path.exists():
            raise FiveTopicAudioError("声音模型来源记录在提交前已出现")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _voice_root(content_id: str) -> Path:
    return PRODUCTION_ROOT / "topics" / content_id / "voice-v01"


def validate_voice_pack(
    content_id: str, *, root_override: Path | None = None
) -> dict[str, Any]:
    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    root = _voice_root(content_id) if root_override is None else Path(root_override)
    reject_reparse_points(root, "五题配音包")
    if not root.is_dir() or root.is_symlink() or {item.name for item in root.iterdir()} != VOICE_FILES:
        raise FiveTopicAudioError(f"{content_id}配音包文件不完整")
    files = {
        filename: safe_package_artifact(root, filename) for filename in VOICE_FILES
    }
    receipt = _load_json(files["voice-receipt-v1.json"], "配音回执")
    audio = receipt.get("audio")
    model_receipt = safe_package_artifact(PRODUCTION_ROOT, MODEL_RECEIPT_NAME)
    if (
        receipt.get("schema") != "benchmark-five-topic-qwen3-voice-v1"
        or receipt.get("status") != "voice_complete"
        or receipt.get("content_id") != content_id
        or receipt.get("script_sha256") != approved["script_sha256"]
        or receipt.get("approval_receipt_sha256")
        != approved["approval_receipt_sha256"]
        or receipt.get("selected_blind_label") != "试听-02"
        or receipt.get("synthetic_voice") is not True
        or receipt.get("target_account_voice_copied_or_cloned") is not False
        or receipt.get("paid_cloud_calls") is not False
        or receipt.get("network_audio_transfer") is not False
        or receipt.get("reference_audio_used") is not False
        or receipt.get("audio_time_stretching_used") is not False
        or receipt.get("ai_disclosure") != AI_DISCLOSURE
        or receipt.get("voice_model_receipt_sha256") != sha256_file(model_receipt)
        or receipt.get("distribution_capability_absent") is not True
        or not isinstance(audio, Mapping)
    ):
        raise FiveTopicAudioError(f"{content_id}配音回执绑定无效")
    if files["script-v1.txt"].read_text(encoding="utf-8") != approved["script"] + "\n":
        raise FiveTopicAudioError(f"{content_id}配音稿与批准稿不一致")
    if files["AI-披露.txt"].read_text(encoding="utf-8") != AI_DISCLOSURE + "\n":
        raise FiveTopicAudioError(f"{content_id} AI配音披露不一致")
    for key, filename in (
        ("raw_sha256", "raw.wav"),
        ("wav_sha256", "voice.wav"),
        ("mp3_sha256", "voice.mp3"),
    ):
        if audio.get(key) != sha256_file(files[filename]):
            raise FiveTopicAudioError(f"{content_id}配音哈希不匹配")
    raw_media = _probe_audio(files["raw.wav"])
    wav_media = _probe_audio(files["voice.wav"])
    mp3_media = _probe_audio(files["voice.mp3"])
    if (
        audio.get("raw_media") != raw_media
        or audio.get("wav_media") != wav_media
        or audio.get("mp3_media") != mp3_media
    ):
        raise FiveTopicAudioError(f"{content_id}配音媒体信息不匹配")
    if (
        raw_media.get("codec") != "pcm_s24le"
        or raw_media.get("sample_rate") != 24000
        or raw_media.get("channels") != 1
        or wav_media.get("codec") != "pcm_s24le"
        or wav_media.get("sample_rate") != 48000
        or wav_media.get("channels") != 1
        or mp3_media.get("codec") != "mp3"
        or mp3_media.get("sample_rate") != 48000
        or mp3_media.get("channels") != 1
        or not 185000 <= int(mp3_media.get("bit_rate", 0)) <= 200000
    ):
        raise FiveTopicAudioError(f"{content_id}配音媒体格式不合格")
    duration = float(wav_media["duration_seconds"])
    normalization = audio.get("normalization")
    measured = _loudnorm_stats(files["voice.wav"])
    measured_mp3 = _loudnorm_stats(files["voice.mp3"])
    expected_padding = minimum_end_padding_seconds(float(raw_media["duration_seconds"]))
    required_normalization_fields = {
        "target_integrated_loudness_lufs",
        "target_true_peak_dbtp",
        "measured_integrated_loudness_lufs",
        "measured_true_peak_dbtp",
        "original_duration_seconds",
        "end_padding_seconds",
        "padding_method",
        "audio_time_stretching_used",
    }
    if (
        not isinstance(normalization, Mapping)
        or not required_normalization_fields.issubset(normalization)
    ):
        raise FiveTopicAudioError(f"{content_id}配音补静音与拉伸字段必须显式记录")
    recorded_padding = float(normalization["end_padding_seconds"])
    recorded_original = float(normalization["original_duration_seconds"])
    if (
        not 30.0 <= duration <= 75.0
        or float(normalization.get("target_integrated_loudness_lufs", 0)) != -19.0
        or float(normalization.get("target_true_peak_dbtp", 0)) != -2.0
        or not -20.5 <= float(normalization.get("measured_integrated_loudness_lufs", 0)) <= -17.5
        or float(normalization.get("measured_true_peak_dbtp", 1)) > -1.5
        or abs(float(normalization.get("measured_integrated_loudness_lufs", 0)) - measured["input_i"]) > 0.11
        or abs(float(normalization.get("measured_true_peak_dbtp", 0)) - measured["input_tp"]) > 0.11
        or not -21.0 <= measured_mp3["input_i"] <= -17.5
        or measured_mp3["input_tp"] > -1.5
        or abs(measured_mp3["input_i"] - measured["input_i"]) > 0.4
        or abs(measured_mp3["input_tp"] - measured["input_tp"]) > 0.4
        or abs(recorded_original - float(raw_media["duration_seconds"])) > 0.01
        or abs(recorded_padding - expected_padding) > 0.01
        or normalization.get("audio_time_stretching_used") is not False
        or normalization.get("padding_method") != "append_silence_only"
        or abs(duration - (float(raw_media["duration_seconds"]) + expected_padding)) > 0.03
        or abs(float(mp3_media["duration_seconds"]) - duration) > 0.03
    ):
        raise FiveTopicAudioError(f"{content_id}配音时长或响度不合格")
    return receipt


def promote_validated_voice_pack(
    *,
    staging: Path,
    destination: Path,
    validate_staging: Callable[[Path], object],
    after_promote: Callable[[], None] | None = None,
) -> object:
    """只有在暂存目录已通过完整校验后，才原子提交为正式配音包。"""
    return promote_validated_directory(
        staging=staging,
        destination=destination,
        validate_staging=validate_staging,
        after_promote=after_promote,
    )


def _atomic_status_update(content_id: str, state: str, next_action: str) -> None:
    path = PRODUCTION_ROOT / "batch-status-v1.json"
    status = _load_json(path, "生产批次状态")
    matches = [item for item in status.get("items", []) if item.get("content_id") == content_id]
    if len(matches) != 1:
        raise FiveTopicAudioError("生产状态没有唯一内容记录")
    matches[0]["state"] = state
    matches[0]["next_action"] = next_action
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        _write_json(temporary, status)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _generate_one(model: Any, content_id: str) -> dict[str, Any]:
    import torch

    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    topic_root = PRODUCTION_ROOT / "topics" / content_id
    topic_root.mkdir(exist_ok=True)
    destination = topic_root / "voice-v01"
    if destination.exists():
        return validate_voice_pack(content_id)
    staging = topic_root / f".voice-v01.staging-{uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        started = time.perf_counter()
        torch.manual_seed(SEED)
        torch.cuda.manual_seed_all(SEED)
        generated, sample_rate = model.generate_voice_design(
            text=approved["script"],
            language="Chinese",
            instruct=VOICE_DIRECTION,
            **generation_options(),
        )
        torch.cuda.synchronize()
        generation_seconds = time.perf_counter() - started
        raw = staging / "raw.wav"
        wav = staging / "voice.wav"
        mp3 = staging / "voice.mp3"
        _save_raw(raw, generated[0], sample_rate)
        normalization = _normalize_with_minimum_duration(raw, wav, mp3)
        (staging / "script-v1.txt").write_text(
            approved["script"] + "\n", encoding="utf-8", newline="\n"
        )
        (staging / "AI-披露.txt").write_text(
            AI_DISCLOSURE + "\n", encoding="utf-8", newline="\n"
        )
        receipt = {
            "schema": "benchmark-five-topic-qwen3-voice-v1",
            "status": "voice_complete",
            "content_id": content_id,
            "topic": approved["topic"],
            "script_sha256": approved["script_sha256"],
            "approval_receipt_sha256": approved["approval_receipt_sha256"],
            "selected_blind_label": "试听-02",
            "voice_model_receipt_sha256": sha256_file(_model_receipt_path()),
            "synthetic_voice": True,
            "target_account_voice_copied_or_cloned": False,
            "audio_time_stretching_used": False,
            "ai_disclosure": AI_DISCLOSURE,
            "audio": {
                "raw_file": "raw.wav",
                "wav_file": "voice.wav",
                "mp3_file": "voice.mp3",
                "raw_sha256": sha256_file(raw),
                "wav_sha256": sha256_file(wav),
                "mp3_sha256": sha256_file(mp3),
                "raw_media": _probe_audio(raw),
                "wav_media": _probe_audio(wav),
                "mp3_media": _probe_audio(mp3),
                "normalization": normalization,
            },
            "generation_seconds": round(generation_seconds, 3),
            "paid_cloud_calls": False,
            "network_audio_transfer": False,
            "reference_audio_used": False,
            "distribution_capability_absent": True,
        }
        _write_json(staging / "voice-receipt-v1.json", receipt)
        verified = promote_validated_voice_pack(
            staging=staging,
            destination=destination,
            validate_staging=lambda candidate: validate_voice_pack(
                content_id, root_override=candidate
            ),
            after_promote=lambda: _atomic_status_update(
                content_id, "voice_complete", "render_2p5d_video"
            ),
        )
        return verified
    except BaseException:
        if (
            staging.exists()
            and staging.parent == topic_root
            and staging.name.startswith(".voice-v01.staging-")
        ):
            shutil.rmtree(staging)
        raise


def generate_all_audio(*, verify_only: bool = False) -> dict[str, Any]:
    validate_production_batch(review_root=REVIEW_ROOT, output_root=PRODUCTION_ROOT)
    provenance = _selection_provenance()
    _ensure_model_receipt(provenance, allow_create=not verify_only)
    completed: list[dict[str, Any]] = []
    missing = [content_id for content_id in EXPECTED_CONTENT_IDS if not _voice_root(content_id).exists()]
    if verify_only and missing:
        raise FiveTopicAudioError(f"缺少配音: {', '.join(missing)}")
    model = None
    failures: list[dict[str, str]] = []
    before = protected_sample_binding(PROJECT_ROOT)
    try:
        if missing:
            _configure_cache(MODEL_ROOT)
            model_path = MODEL_ROOT / VOICE_DESIGN_MODEL_DIR
            reject_reparse_points(model_path, "VoiceDesign模型")
            model = _load_model(model_path)
        for content_id in EXPECTED_CONTENT_IDS:
            try:
                receipt = (
                    validate_voice_pack(content_id)
                    if _voice_root(content_id).exists()
                    else _generate_one(model, content_id)
                )
                completed.append(
                    {
                        "content_id": content_id,
                        "duration_seconds": receipt["audio"]["wav_media"]["duration_seconds"],
                        "wav_sha256": receipt["audio"]["wav_sha256"],
                    }
                )
            except (FiveTopicAudioError, FiveTopicProductionError, OSError, RuntimeError, ValueError) as exc:
                failures.append({"content_id": content_id, "error": str(exc)})
                if not verify_only:
                    _atomic_status_update(content_id, "voice_failed", "retry_local_voice")
    finally:
        if model is not None:
            del model
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
    after = protected_sample_binding(PROJECT_ROOT)
    if before != after:
        raise FiveTopicAudioError("受保护的既有正式样片在批量配音期间发生变化")
    return {
        "status": "voice_complete" if not failures else "voice_partial_failure",
        "batch_id": "HB20260829",
        "completed": completed,
        "failures": failures,
        "distribution_capability_absent": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = generate_all_audio(verify_only=args.verify_only)
    except (
        FiveTopicAudioError,
        FiveTopicProductionError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "voice_complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
