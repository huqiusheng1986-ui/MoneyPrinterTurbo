"""Render the human-selected Qwen3 full-script voice into an isolated 2.5D sample."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence
import unicodedata

import numpy as np


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = Path(__file__).resolve().parent
for root in (PROJECT_ROOT, SCRIPTS_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from app.services.benchmark_2p5d_sample import (  # noqa: E402
    ASSET_SHA256,
    WORK_CANVAS_SIZE,
    _layer_set,
    _measure_media_loudness,
    _render_frame,
    assert_no_publish_contract,
    build_encoded_frame_qa,
    build_storyboard,
    default_rewrite_payload,
    inspect_render,
    render_animation,
    sha256_file,
    validate_green_concept,
    validate_hash_bound_file,
)
from app.services.benchmark_neural_voice_audition import (  # noqa: E402
    TimelineCue,
    retime_storyboard,
)
from render_qwen3_round3_fullscript import (  # noqa: E402
    APPROVED_ASR_RUNTIME_VERSIONS,
    ASR_MODEL_ID,
    ASR_MODEL_REVISION,
    ASR_MODEL_ROOT,
    FULLSCRIPT_TEXT,
    Qwen3Round3Error,
    current_asr_runtime_versions,
    reject_reparse_points,
    validate_fullscript_pack,
)


class SelectedSampleError(ValueError):
    """The selected-voice 2.5D sample is unsafe, inconsistent, or incomplete."""


SELECTED_DURATION_SECONDS = 39.28
SELECTED_WAV_SHA256 = (
    "73d7ff6c56f8f7550420bd1c57da64a914df88c7ffdac0ab1cb2e4007ec85f75"
)
SELECTED_MP3_SHA256 = (
    "3144508242f92072eb3565a2a0e900bfbd3dc2d8a12da6adbb2a806d4a3fc436"
)
DEFAULT_VOICE_PACK = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "voice-auditions"
    / "qwen3-round3-fullscript"
)
DEFAULT_ASSET = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "assets"
    / "sample-003-2p5d"
    / "meal-observation-2p5d-bg-v1.png"
)
DEFAULT_OUTPUT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "sample-005-2p5d-qwen3-selected"
)
CATALOG_PATH = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)
MEDICAL_REVIEWER = "胡秋生"
AI_DISCLOSURE = "本视频使用人工智能合成配音。"
PREVIEW_TIMESTAMPS = (10.8, 24.2, 38.0)
IMMUTABLE_ARTIFACT_SHA256 = {
    "render/draft.mp4": (
        "3c298b0b54bb8866ad469d32e8f130e6a3df465657597adbd9c6699fc7e233c9"
    ),
    "preview/critical-frame-qa.png": (
        "a9275542e96dbedbccd8f782e7fe0199cef57ec9625e7dd0f185f3b03b1a056f"
    ),
    "word-alignment-v1.json": (
        "84eaefa1a6b455b9e894e67234e9566b8f747bd3a012080d044fa95924d29212"
    ),
    "selected-voice-render-receipt-v1.json": (
        "6832a7f65cb156f308e38b3231a23aa15cf92ac27d35949b6a3536cfac1a078d"
    ),
}
ALLOWED_FILES = frozenset(
    {
        "AI-披露.txt",
        "evidence-receipt-v1.json",
        "medical-review-v1.json",
        "preview",
        "render",
        "selected-voice-render-receipt-v1.json",
        "storyboard-v1.json",
        "subtitles.srt",
        "transcript-v1.json",
        "word-alignment-v1.json",
    }
)
_CUE_ROWS = (
    (0.0, 1.38, "你是不是也有过这种时候"),
    (2.16, 4.78, "中午饭刚吃完，眼皮就开始打架"),
    (5.86, 7.26, "很多人第一反应就是"),
    (7.98, 9.26, "是不是这顿饭吃错了"),
    (10.04, 11.6, "先别急，真不一定"),
    (12.88, 13.84, "昨晚没睡踏实"),
    (14.18, 15.1, "上午又一直坐着"),
    (16.0, 18.3, "人到了中午，本来就容易没精神"),
    (19.62, 21.54, "所以，先别急着给自己下结论"),
    (22.36, 23.38, "连续记上三天"),
    (23.92, 24.72, "昨晚睡得怎么样"),
    (25.26, 25.74, "吃了什么"),
    (26.14, 26.76, "上午动没动"),
    (28.14, 29.74, "把这几件事放在一起看"),
    (30.2, 31.56, "通常更容易找到线索"),
    (32.28, 33.64, "如果白天总是犯困"),
    (34.02, 34.68, "原因不清楚"),
    (35.32, 36.5, "或者已经影响生活"),
    (37.08, 39.1, "最好咨询医生或医疗专业人员"),
)


def normalize_spoken_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(
        character.lower()
        for character in normalized
        if not unicodedata.category(character).startswith(("P", "Z"))
    )


def _write_json(path: Path, payload: object) -> None:
    assert_no_publish_contract(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SelectedSampleError(f"cannot read valid JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise SelectedSampleError(f"JSON root must be an object: {path.name}")
    assert_no_publish_contract(payload)
    return payload


def _same_location(actual: Path, expected: Path) -> bool:
    return Path(os.path.abspath(actual)) == Path(os.path.abspath(expected))


def require_selected_locations(*, voice_pack: Path, asset: Path, output: Path) -> None:
    if not _same_location(voice_pack, DEFAULT_VOICE_PACK):
        raise SelectedSampleError("selected voice pack path is not approved")
    if not _same_location(asset, DEFAULT_ASSET):
        raise SelectedSampleError("visual asset path is not approved")
    if not _same_location(output, DEFAULT_OUTPUT):
        raise SelectedSampleError("sample output path is not approved")
    reject_reparse_points(voice_pack, "selected voice pack")
    reject_reparse_points(asset, "selected visual asset")
    reject_reparse_points(output.parent, "selected sample parent")
    if output.exists():
        reject_reparse_points(output, "selected sample output")


def build_selected_cues() -> list[dict[str, object]]:
    cues = [
        {
            "sequence": index,
            "start_seconds": start,
            "end_seconds": end,
            "text": text,
        }
        for index, (start, end, text) in enumerate(_CUE_ROWS, start=1)
    ]
    previous_end = -1.0
    for cue in cues:
        start = float(cue["start_seconds"])
        end = float(cue["end_seconds"])
        if (
            start < previous_end
            or not 0 <= start < end <= SELECTED_DURATION_SECONDS
            or len(str(cue["text"])) > 18
        ):
            raise SelectedSampleError("selected subtitle timing is invalid")
        previous_end = end
    if normalize_spoken_text(
        "".join(str(cue["text"]) for cue in cues)
    ) != normalize_spoken_text(FULLSCRIPT_TEXT):
        raise SelectedSampleError("selected subtitle text does not cover the approved script")
    return cues


def _timeline_cues(cues: Sequence[Mapping[str, object]]) -> tuple[TimelineCue, ...]:
    return tuple(
        TimelineCue(
            text=str(cue["text"]),
            start_seconds=float(cue["start_seconds"]),
            end_seconds=float(cue["end_seconds"]),
        )
        for cue in cues
    )


def build_selected_storyboard(
    cues: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    storyboard = retime_storyboard(
        build_storyboard(),
        _timeline_cues(cues),
        duration_seconds=SELECTED_DURATION_SECONDS,
        phase_end_cue_indexes=(1, 4, 5, 7, 12),
    )
    storyboard["ai_voice_disclosure"] = "AI配音"
    return storyboard


def _srt_timestamp(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


def build_srt(cues: Sequence[Mapping[str, object]]) -> str:
    blocks = []
    for cue in cues:
        blocks.append(
            "\n".join(
                (
                    str(cue["sequence"]),
                    f"{_srt_timestamp(float(cue['start_seconds']))} --> "
                    f"{_srt_timestamp(float(cue['end_seconds']))}",
                    str(cue["text"]),
                )
            )
        )
    return "\n\n".join(blocks) + "\n"


def build_evidence_receipt() -> dict[str, object]:
    return {
        "schema": "benchmark-selected-voice-evidence-v1",
        "accessed_on": "2026-08-29",
        "claim_boundary": (
            "只支持睡眠、活动与持续困倦需要专业评估的日常健康背景；"
            "不证明某顿饭是原因，也不用于诊断。"
        ),
        "sources": [
            {
                "organization": "NHS",
                "title": "Tiredness and fatigue",
                "url": "https://www.nhs.uk/symptoms/tiredness-and-fatigue/",
                "supports": (
                    "疲倦可能有多种常见背景；若持续、原因不明或影响日常生活，"
                    "应寻求医疗专业人员评估，避免自行诊断。"
                ),
            },
            {
                "organization": "CDC",
                "title": "About Sleep",
                "url": "https://www.cdc.gov/sleep/about/index.html",
                "supports": (
                    "睡眠质量与白天正常活动有关；睡眠记录可同时记下睡眠、"
                    "小睡与运动等情境。"
                ),
            },
        ],
    }


def validate_selected_source(voice_pack: Path) -> dict[str, object]:
    if not _same_location(voice_pack, DEFAULT_VOICE_PACK):
        raise SelectedSampleError("selected voice pack path is not approved")
    verified = validate_fullscript_pack(voice_pack)
    wav = voice_pack / "selected-02-fullscript.wav"
    mp3 = voice_pack / "selected-02-fullscript.mp3"
    manifest = voice_pack / "manifest-v1.json"
    asr = voice_pack / "asr-receipt-v1.json"
    if (
        verified.get("selected_blind_label") != "试听-02"
        or verified.get("formal_sample_replaced") is not False
        or verified.get("asr_text_match") is not True
        or abs(float(verified.get("duration_seconds", 0)) - SELECTED_DURATION_SECONDS)
        > 0.01
        or validate_hash_bound_file(wav, SELECTED_WAV_SHA256, "selected WAV")
        != SELECTED_WAV_SHA256
        or validate_hash_bound_file(mp3, SELECTED_MP3_SHA256, "selected MP3")
        != SELECTED_MP3_SHA256
    ):
        raise SelectedSampleError("selected voice source is not the approved winner")
    return {
        **verified,
        "voice_pack_manifest_sha256": sha256_file(manifest),
        "asr_receipt_sha256": sha256_file(asr),
    }


def _expected_medical_review(
    gate: Mapping[str, object], cues: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    return {
        "schema": "benchmark-selected-voice-medical-review-v1",
        "status": "approved_for_draft_production",
        "reviewer": MEDICAL_REVIEWER,
        "classification": "green",
        "script_sha256": hashlib.sha256(FULLSCRIPT_TEXT.encode("utf-8")).hexdigest(),
        "spoken_text_sha256": hashlib.sha256(
            "".join(str(cue["text"]) for cue in cues).encode("utf-8")
        ).hexdigest(),
        "production_text_sha256": gate["production_text_sha256"],
        "scope": "general wellness observation; not diagnosis or treatment",
        "medical_escalation_is_spoken": True,
    }


def _expected_transcript(
    cues: Sequence[Mapping[str, object]], alignment_sha256: str
) -> dict[str, object]:
    return {
        "schema": "benchmark-qwen3-selected-transcript-v1",
        "language": "zh-CN",
        "selected_blind_label": "试听-02",
        "script": FULLSCRIPT_TEXT,
        "script_sha256": hashlib.sha256(FULLSCRIPT_TEXT.encode("utf-8")).hexdigest(),
        "alignment": {
            "method": "offline faster-whisper word timestamps grouped into safe subtitle lines",
            "model": ASR_MODEL_ID,
            "model_revision": ASR_MODEL_REVISION,
            "machine_check_only": True,
            "receipt_path": "word-alignment-v1.json",
            "receipt_sha256": alignment_sha256,
        },
        "medical_escalation_spoken": True,
        "cues": list(cues),
    }


def _safe_relative_path(value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise SelectedSampleError(f"{label} path is invalid")
    relative = Path(value)
    if relative.is_absolute() or any(
        part in {"", ".", ".."} for part in relative.parts
    ):
        raise SelectedSampleError(f"{label} path must be relative")
    return relative


def _safe_directory(root: Path, relative: str, label: str) -> Path:
    relative_path = _safe_relative_path(relative, label)
    root_absolute = Path(os.path.abspath(root))
    candidate = root_absolute / relative_path
    reject_reparse_points(root_absolute, label)
    reject_reparse_points(candidate, label)
    try:
        root_resolved = root_absolute.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_resolved)
    except (OSError, ValueError) as exc:
        raise SelectedSampleError(f"{label} path escapes selected sample") from exc
    if resolved.is_symlink() or not resolved.is_dir():
        raise SelectedSampleError(f"{label} must be a regular directory")
    return resolved


def _safe_artifact(root: Path, relative: str, label: str) -> Path:
    relative_path = _safe_relative_path(relative, label)
    root_absolute = Path(os.path.abspath(root))
    candidate = root_absolute / relative_path
    reject_reparse_points(root_absolute, label)
    reject_reparse_points(candidate, label)
    try:
        root_resolved = root_absolute.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_resolved)
    except (OSError, ValueError) as exc:
        raise SelectedSampleError(f"{label} path escapes selected sample") from exc
    if resolved.is_symlink() or not resolved.is_file():
        raise SelectedSampleError(f"{label} must be a regular file")
    return resolved


def _artifact(root: Path, relative: str) -> dict[str, object]:
    path = _safe_artifact(root, relative, f"selected artifact {relative}")
    return {"path": relative, "sha256": sha256_file(path), "bytes": path.stat().st_size}


def _validate_immutable_artifact_anchors(root: Path) -> None:
    """Bind the approved review deliverable outside its self-reported receipt."""
    for relative, expected_sha256 in IMMUTABLE_ARTIFACT_SHA256.items():
        path = _safe_artifact(root, relative, f"immutable artifact {relative}")
        if sha256_file(path) != expected_sha256:
            raise SelectedSampleError(f"immutable artifact changed: {relative}")


def _decode_audio_f32(path: Path) -> np.ndarray:
    completed = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "f32le",
            "pipe:1",
        ],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0 or not completed.stdout:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise SelectedSampleError(f"cannot decode selected audio: {detail}")
    samples = np.frombuffer(completed.stdout, dtype="<f4")
    if samples.size < 48_000:
        raise SelectedSampleError("selected audio decode is unexpectedly short")
    return samples


def verify_render_audio_match(render_path: Path, approved_wav: Path) -> dict[str, object]:
    """Prove that the final encoded audio is the approved narration, allowing AAC loss."""
    rendered = _decode_audio_f32(render_path)
    approved = _decode_audio_f32(approved_wav)
    compared_samples = min(rendered.size, approved.size)
    rendered_window = rendered[:compared_samples].astype(np.float64, copy=False)
    approved_window = approved[:compared_samples].astype(np.float64, copy=False)
    denominator = float(
        np.linalg.norm(rendered_window) * np.linalg.norm(approved_window)
    )
    if denominator <= 0:
        raise SelectedSampleError("approved voice comparison is silent")
    correlation = float(np.dot(rendered_window, approved_window) / denominator)
    duration_delta = abs(rendered.size - approved.size) / 48_000
    minimum_correlation = 0.999
    maximum_duration_delta = 0.03
    if (
        correlation < minimum_correlation
        or duration_delta > maximum_duration_delta
    ):
        raise SelectedSampleError("final render audio is not the approved voice")
    return {
        "algorithm": "pcm-f32le-48k-mono-normalized-correlation-v1",
        "sample_rate_hz": 48_000,
        "compared_samples": int(compared_samples),
        "correlation": round(correlation, 8),
        "minimum_correlation": minimum_correlation,
        "duration_delta_seconds": round(duration_delta, 6),
        "maximum_duration_delta_seconds": maximum_duration_delta,
        "approved_wav_sha256": SELECTED_WAV_SHA256,
    }


def _decode_video_frame(render_path: Path, timestamp: float) -> np.ndarray:
    width, height = WORK_CANVAS_SIZE
    completed = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(render_path),
            "-ss",
            f"{timestamp:.6f}",
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:{height}:flags=lanczos",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        check=False,
        capture_output=True,
    )
    expected_bytes = width * height * 3
    if completed.returncode != 0 or len(completed.stdout) != expected_bytes:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise SelectedSampleError(f"cannot decode selected video frame: {detail}")
    return np.frombuffer(completed.stdout, dtype=np.uint8).reshape(height, width, 3)


def verify_render_visual_match(
    render_path: Path,
    approved_asset: Path,
    storyboard: Mapping[str, object],
    cues: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Compare decoded hook/final frames to the approved deterministic renderer."""
    validate_hash_bound_file(approved_asset, ASSET_SHA256, "selected visual asset")
    layers = _layer_set(approved_asset)
    timestamps = (0.5, 38.0)
    minimum_correlation = 0.995
    maximum_mean_absolute_error = 4.0
    frames: list[dict[str, object]] = []
    for timestamp in timestamps:
        expected_image = _render_frame(
            layers,
            time_seconds=timestamp,
            duration_seconds=SELECTED_DURATION_SECONDS,
            storyboard=storyboard,
            cues=cues,
        )
        expected = np.asarray(expected_image, dtype=np.uint8)
        decoded = _decode_video_frame(render_path, timestamp)
        expected_float = expected.astype(np.float64).reshape(-1)
        decoded_float = decoded.astype(np.float64).reshape(-1)
        expected_centered = expected_float - float(expected_float.mean())
        decoded_centered = decoded_float - float(decoded_float.mean())
        denominator = float(
            np.linalg.norm(expected_centered) * np.linalg.norm(decoded_centered)
        )
        if denominator <= 0:
            raise SelectedSampleError("approved visual comparison is blank")
        correlation = float(
            np.dot(expected_centered, decoded_centered) / denominator
        )
        mean_absolute_error = float(np.mean(np.abs(expected_float - decoded_float)))
        if (
            correlation < minimum_correlation
            or mean_absolute_error > maximum_mean_absolute_error
        ):
            raise SelectedSampleError(
                "final render visual does not match approved hook/final frames"
            )
        frames.append(
            {
                "timestamp_seconds": timestamp,
                "cue_sequence": 1 if timestamp == timestamps[0] else len(cues),
                "expected_rgb_sha256": hashlib.sha256(expected.tobytes()).hexdigest(),
                "correlation": round(correlation, 8),
                "minimum_correlation": minimum_correlation,
                "mean_absolute_error": round(mean_absolute_error, 6),
                "maximum_mean_absolute_error": maximum_mean_absolute_error,
            }
        )
    return {
        "algorithm": "decoded-rgb-hook-final-correlation-v1",
        "decoded_size": list(WORK_CANVAS_SIZE),
        "frames": frames,
    }


def _group_words_into_cues(
    words: Sequence[Mapping[str, object]],
    cues: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    groups: list[dict[str, object]] = []
    word_index = 0
    for cue in cues:
        expected = normalize_spoken_text(str(cue["text"]))
        collected = ""
        start_index = word_index
        while word_index < len(words) and len(collected) < len(expected):
            piece = normalize_spoken_text(str(words[word_index]["text"]))
            if not piece or not expected.startswith(collected + piece):
                raise SelectedSampleError("word alignment does not follow subtitle text")
            collected += piece
            word_index += 1
        if collected != expected or start_index == word_index:
            raise SelectedSampleError("word alignment does not cover a subtitle cue")
        first = words[start_index]
        last = words[word_index - 1]
        groups.append(
            {
                "cue_sequence": cue["sequence"],
                "word_start_index": start_index,
                "word_end_index": word_index - 1,
                "start_seconds": first["start_seconds"],
                "end_seconds": last["end_seconds"],
                "text": cue["text"],
            }
        )
    if word_index != len(words):
        raise SelectedSampleError("word alignment has unassigned words")
    return groups


def record_word_alignment_receipt(
    source_mp3: Path,
    *,
    upstream_asr_receipt_sha256: str,
) -> dict[str, object]:
    """Create a local word-timestamp trace for the committed subtitle boundaries."""
    validate_hash_bound_file(source_mp3, SELECTED_MP3_SHA256, "alignment MP3")
    runtime_versions = current_asr_runtime_versions()
    from faster_whisper import WhisperModel

    model = WhisperModel(
        str(ASR_MODEL_ROOT), device="cpu", compute_type="int8", local_files_only=True
    )
    generated, _ = model.transcribe(
        str(source_mp3),
        language="zh",
        beam_size=5,
        vad_filter=True,
        word_timestamps=True,
    )
    words: list[dict[str, object]] = []
    for segment in generated:
        for word in segment.words or ():
            text = word.word.strip()
            if not normalize_spoken_text(text):
                continue
            words.append(
                {
                    "index": len(words),
                    "start_seconds": round(float(word.start), 2),
                    "end_seconds": round(float(word.end), 2),
                    "text": text,
                }
            )
    cues = build_selected_cues()
    receipt = {
        "schema": "benchmark-qwen3-selected-word-alignment-v1",
        "source_mp3_sha256": SELECTED_MP3_SHA256,
        "upstream_asr_receipt_sha256": upstream_asr_receipt_sha256,
        "model": {
            "id": ASR_MODEL_ID,
            "revision": ASR_MODEL_REVISION,
            "word_timestamps": True,
        },
        "runtime_versions": runtime_versions,
        "words": words,
        "cue_groups": _group_words_into_cues(words, cues),
    }
    validate_word_alignment_receipt(
        receipt,
        cues,
        expected_asr_receipt_sha256=upstream_asr_receipt_sha256,
    )
    return receipt


def validate_word_alignment_receipt(
    receipt: Mapping[str, object],
    cues: Sequence[Mapping[str, object]],
    *,
    expected_asr_receipt_sha256: str | None = None,
) -> dict[str, int]:
    if (
        receipt.get("schema") != "benchmark-qwen3-selected-word-alignment-v1"
        or receipt.get("source_mp3_sha256") != SELECTED_MP3_SHA256
        or receipt.get("model")
        != {
            "id": ASR_MODEL_ID,
            "revision": ASR_MODEL_REVISION,
            "word_timestamps": True,
        }
        or receipt.get("runtime_versions") != APPROVED_ASR_RUNTIME_VERSIONS
    ):
        raise SelectedSampleError("word alignment provenance is invalid")
    if (
        expected_asr_receipt_sha256 is not None
        and receipt.get("upstream_asr_receipt_sha256")
        != expected_asr_receipt_sha256
    ):
        raise SelectedSampleError("word alignment upstream receipt changed")
    words = receipt.get("words")
    groups = receipt.get("cue_groups")
    if not isinstance(words, list) or not isinstance(groups, list):
        raise SelectedSampleError("word alignment rows are invalid")
    previous_end = -1.0
    for index, word in enumerate(words):
        if not isinstance(word, Mapping) or word.get("index") != index:
            raise SelectedSampleError("word alignment index is invalid")
        start = word.get("start_seconds")
        end = word.get("end_seconds")
        text = word.get("text")
        if (
            not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
            or not isinstance(text, str)
            or not normalize_spoken_text(text)
            or float(start) < previous_end
            or not 0 <= float(start) < float(end) <= SELECTED_DURATION_SECONDS
        ):
            raise SelectedSampleError("word alignment timestamp is invalid")
        previous_end = float(end)
    expected_groups = _group_words_into_cues(words, cues)
    if groups != expected_groups:
        raise SelectedSampleError("word alignment cue boundary changed")
    for cue, group in zip(cues, groups, strict=True):
        if (
            float(group["start_seconds"]) != float(cue["start_seconds"])
            or float(group["end_seconds"]) != float(cue["end_seconds"])
        ):
            raise SelectedSampleError("word alignment does not bind subtitle timing")
    return {"word_count": len(words), "cue_count": len(groups)}


def _validate_selected_sample_contents(output: Path) -> dict[str, object]:
    if output.is_symlink() or not output.is_dir():
        raise SelectedSampleError("selected sample directory is missing or unsafe")
    reject_reparse_points(output, "selected sample")
    if {item.name for item in output.iterdir()} != ALLOWED_FILES:
        raise SelectedSampleError("selected sample file set is invalid")
    preview_directory = _safe_directory(output, "preview", "selected preview directory")
    render_directory = _safe_directory(output, "render", "selected render directory")
    if {item.name for item in preview_directory.iterdir()} != {
        "critical-frame-qa.png"
    }:
        raise SelectedSampleError("selected sample preview file set is invalid")
    if {item.name for item in render_directory.iterdir()} != {"draft.mp4"}:
        raise SelectedSampleError("selected sample render file set is invalid")
    _validate_immutable_artifact_anchors(output)

    source = validate_selected_source(DEFAULT_VOICE_PACK)
    validate_hash_bound_file(DEFAULT_ASSET, ASSET_SHA256, "selected visual asset")
    reject_reparse_points(DEFAULT_ASSET, "selected visual asset")
    cues = build_selected_cues()
    storyboard = build_selected_storyboard(cues)
    gate = validate_green_concept(
        CATALOG_PATH,
        default_rewrite_payload(),
        storyboard=storyboard,
        cues=cues,
    )
    alignment_path = _safe_artifact(
        output, "word-alignment-v1.json", "selected word alignment"
    )
    alignment = _load_json(alignment_path)
    alignment_summary = validate_word_alignment_receipt(
        alignment,
        cues,
        expected_asr_receipt_sha256=str(source["asr_receipt_sha256"]),
    )
    alignment_sha256 = sha256_file(alignment_path)
    if _load_json(
        _safe_artifact(output, "storyboard-v1.json", "selected storyboard")
    ) != storyboard:
        raise SelectedSampleError("selected storyboard changed")
    if _load_json(
        _safe_artifact(output, "transcript-v1.json", "selected transcript")
    ) != _expected_transcript(cues, alignment_sha256):
        raise SelectedSampleError("selected transcript changed")
    if _safe_artifact(
        output, "subtitles.srt", "selected subtitles"
    ).read_text(encoding="utf-8") != build_srt(cues):
        raise SelectedSampleError("selected subtitles changed")
    if _load_json(
        _safe_artifact(output, "medical-review-v1.json", "selected medical review")
    ) != _expected_medical_review(gate, cues):
        raise SelectedSampleError("medical approval receipt changed")
    if _load_json(
        _safe_artifact(output, "evidence-receipt-v1.json", "selected evidence")
    ) != build_evidence_receipt():
        raise SelectedSampleError("medical evidence receipt changed")
    if _safe_artifact(
        output, "AI-披露.txt", "selected AI disclosure"
    ).read_text(encoding="utf-8").strip() != AI_DISCLOSURE:
        raise SelectedSampleError("AI disclosure changed")

    draft = _safe_artifact(output, "render/draft.mp4", "selected final render")
    render = inspect_render(draft, expected_duration=SELECTED_DURATION_SECONDS)
    loudness = _measure_media_loudness(draft)
    audio_match = verify_render_audio_match(
        draft, DEFAULT_VOICE_PACK / "selected-02-fullscript.wav"
    )
    visual_match = verify_render_visual_match(
        draft, DEFAULT_ASSET, storyboard, cues
    )
    if abs(loudness["integrated_loudness_lufs"] - (-19.0)) > 0.5:
        raise SelectedSampleError("selected sample loudness is outside review limits")
    if loudness["true_peak_dbtp"] > -1.5:
        raise SelectedSampleError("selected sample true peak is outside review limits")
    _safe_artifact(output, "preview/critical-frame-qa.png", "selected final preview")
    preview_receipt = _artifact(output, "preview/critical-frame-qa.png")
    receipt_path = _safe_artifact(
        output,
        "selected-voice-render-receipt-v1.json",
        "selected review receipt",
    )
    receipt = _load_json(receipt_path)
    expected_receipt = {
        "schema": "benchmark-qwen3-selected-2p5d-review-v1",
        "status": "ready_for_human_review",
        "selected_blind_label": "试听-02",
        "formal_sample_replaced": False,
        "distribution_capability_absent": True,
        "source": {
            "wav_sha256": source["wav_sha256"],
            "mp3_sha256": source["mp3_sha256"],
            "voice_pack_manifest_sha256": source["voice_pack_manifest_sha256"],
            "asr_receipt_sha256": source["asr_receipt_sha256"],
        },
        "voice": {
            "provider": "Qwen3-TTS VoiceDesign",
            "synthetic_voice": True,
            "ai_disclosure": AI_DISCLOSURE,
            "target_account_voice_copied_or_cloned": False,
            "audio_time_stretching_used": False,
            "final_render_match": audio_match,
        },
        "visual": {
            "asset_sha256": ASSET_SHA256,
            "original_project_visual_reused": True,
            "target_account_media_used": False,
            "on_frame_ai_voice_disclosure": "AI配音",
            "final_render_match": visual_match,
            "canvas": [1080, 1920],
            "fps": 24,
        },
        "alignment": {
            "path": "word-alignment-v1.json",
            "sha256": alignment_sha256,
            **alignment_summary,
        },
        "medical_review": _expected_medical_review(gate, cues),
        "render": {**render, **loudness, "path": "render/draft.mp4"},
        "preview": {
            **preview_receipt,
            "source": "decoded_final_mp4",
            "timestamps_seconds": list(PREVIEW_TIMESTAMPS),
            "width": 1080,
            "height": 640,
        },
        "artifacts": [
            _artifact(output, relative)
            for relative in (
                "AI-披露.txt",
                "evidence-receipt-v1.json",
                "medical-review-v1.json",
                "preview/critical-frame-qa.png",
                "render/draft.mp4",
                "storyboard-v1.json",
                "subtitles.srt",
                "transcript-v1.json",
                "word-alignment-v1.json",
            )
        ],
    }
    if receipt != expected_receipt:
        raise SelectedSampleError("selected sample review receipt changed")
    assert_no_publish_contract(receipt)
    return {
        "status": receipt["status"],
        "selected_blind_label": receipt["selected_blind_label"],
        "formal_sample_replaced": receipt["formal_sample_replaced"],
        "distribution_capability_absent": receipt["distribution_capability_absent"],
        "duration_seconds": render["duration_seconds"],
        "integrated_loudness_lufs": loudness["integrated_loudness_lufs"],
        "true_peak_dbtp": loudness["true_peak_dbtp"],
        "draft_sha256": render["sha256"],
    }


def validate_selected_sample(output: Path) -> dict[str, object]:
    if not _same_location(output, DEFAULT_OUTPUT):
        raise SelectedSampleError("selected sample must remain in its isolated directory")
    return _validate_selected_sample_contents(output)


def _populate(output: Path) -> None:
    source = validate_selected_source(DEFAULT_VOICE_PACK)
    validate_hash_bound_file(DEFAULT_ASSET, ASSET_SHA256, "selected visual asset")
    cues = build_selected_cues()
    storyboard = build_selected_storyboard(cues)
    gate = validate_green_concept(
        CATALOG_PATH,
        default_rewrite_payload(),
        storyboard=storyboard,
        cues=cues,
    )
    alignment = record_word_alignment_receipt(
        DEFAULT_VOICE_PACK / "selected-02-fullscript.mp3",
        upstream_asr_receipt_sha256=str(source["asr_receipt_sha256"]),
    )
    _write_json(output / "word-alignment-v1.json", alignment)
    alignment_sha256 = sha256_file(output / "word-alignment-v1.json")
    alignment_summary = validate_word_alignment_receipt(
        alignment,
        cues,
        expected_asr_receipt_sha256=str(source["asr_receipt_sha256"]),
    )
    _write_json(output / "storyboard-v1.json", storyboard)
    _write_json(
        output / "transcript-v1.json", _expected_transcript(cues, alignment_sha256)
    )
    (output / "subtitles.srt").write_text(build_srt(cues), encoding="utf-8")
    _write_json(output / "medical-review-v1.json", _expected_medical_review(gate, cues))
    _write_json(output / "evidence-receipt-v1.json", build_evidence_receipt())
    (output / "AI-披露.txt").write_text(AI_DISCLOSURE + "\n", encoding="utf-8")
    draft = output / "render" / "draft.mp4"
    render_animation(
        DEFAULT_ASSET,
        DEFAULT_VOICE_PACK / "selected-02-fullscript.wav",
        draft,
        duration_seconds=SELECTED_DURATION_SECONDS,
        storyboard=storyboard,
        cues=cues,
    )
    render = inspect_render(draft, expected_duration=SELECTED_DURATION_SECONDS)
    loudness = _measure_media_loudness(draft)
    audio_match = verify_render_audio_match(
        draft, DEFAULT_VOICE_PACK / "selected-02-fullscript.wav"
    )
    visual_match = verify_render_visual_match(
        draft, DEFAULT_ASSET, storyboard, cues
    )
    preview_path = output / "preview" / "critical-frame-qa.png"
    preview = build_encoded_frame_qa(
        draft, preview_path, timestamps=PREVIEW_TIMESTAMPS
    )
    medical_review = _expected_medical_review(gate, cues)
    receipt = {
        "schema": "benchmark-qwen3-selected-2p5d-review-v1",
        "status": "ready_for_human_review",
        "selected_blind_label": "试听-02",
        "formal_sample_replaced": False,
        "distribution_capability_absent": True,
        "source": {
            "wav_sha256": source["wav_sha256"],
            "mp3_sha256": source["mp3_sha256"],
            "voice_pack_manifest_sha256": source["voice_pack_manifest_sha256"],
            "asr_receipt_sha256": source["asr_receipt_sha256"],
        },
        "voice": {
            "provider": "Qwen3-TTS VoiceDesign",
            "synthetic_voice": True,
            "ai_disclosure": AI_DISCLOSURE,
            "target_account_voice_copied_or_cloned": False,
            "audio_time_stretching_used": False,
            "final_render_match": audio_match,
        },
        "visual": {
            "asset_sha256": ASSET_SHA256,
            "original_project_visual_reused": True,
            "target_account_media_used": False,
            "on_frame_ai_voice_disclosure": "AI配音",
            "final_render_match": visual_match,
            "canvas": [1080, 1920],
            "fps": 24,
        },
        "alignment": {
            "path": "word-alignment-v1.json",
            "sha256": alignment_sha256,
            **alignment_summary,
        },
        "medical_review": medical_review,
        "render": {**render, **loudness, "path": "render/draft.mp4"},
        "preview": {
            "path": "preview/critical-frame-qa.png",
            "sha256": preview["sha256"],
            "bytes": preview["bytes"],
            "source": preview["source"],
            "timestamps_seconds": preview["timestamps_seconds"],
            "width": preview["width"],
            "height": preview["height"],
        },
        "artifacts": [
            _artifact(output, relative)
            for relative in (
                "AI-披露.txt",
                "evidence-receipt-v1.json",
                "medical-review-v1.json",
                "preview/critical-frame-qa.png",
                "render/draft.mp4",
                "storyboard-v1.json",
                "subtitles.srt",
                "transcript-v1.json",
                "word-alignment-v1.json",
            )
        ],
    }
    _write_json(output / "selected-voice-render-receipt-v1.json", receipt)


def build_selected_sample(
    *, voice_pack: Path, asset: Path, output: Path
) -> dict[str, object]:
    require_selected_locations(voice_pack=voice_pack, asset=asset, output=output)
    if output.exists():
        return validate_selected_sample(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.parent / f".{output.name}.staging-{os.getpid()}-{time.time_ns()}"
    if staging.exists():
        raise SelectedSampleError("owned selected-sample staging path already exists")
    staging.mkdir()
    try:
        _populate(staging)
        _validate_selected_sample_contents(staging)
        if output.exists() or staging.is_symlink() or not staging.is_dir():
            raise SelectedSampleError("selected sample staging is unsafe")
        staging.replace(output)
    except BaseException:
        if (
            staging.exists()
            and staging.parent == output.parent
            and staging.name.startswith(f".{output.name}.staging-")
        ):
            shutil.rmtree(staging)
        raise
    return validate_selected_sample(output)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="将人工盲选第一名配音接入独立2.5D健康知识审核样片"
    )
    parser.add_argument("--voice-pack", type=Path, default=DEFAULT_VOICE_PACK)
    parser.add_argument("--asset", type=Path, default=DEFAULT_ASSET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--verify-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.verify_only:
            receipt = validate_selected_sample(args.output)
        else:
            receipt = build_selected_sample(
                voice_pack=args.voice_pack,
                asset=args.asset,
                output=args.output,
            )
    except (
        SelectedSampleError,
        Qwen3Round3Error,
        OSError,
        ValueError,
        RuntimeError,
    ) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
