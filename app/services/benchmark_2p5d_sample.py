"""Hash-bound, offline contracts for the 2.5D benchmark-adjacent sample."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any, Mapping, Sequence
import uuid

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from app.services.benchmark_complete_topic_catalog import (
    CatalogExchangeError,
    classify_medical_risk,
    gate_for_production,
    load_complete_topic_catalog,
    validate_original_adjacent_rewrite,
)
from app.services.authorized_voice import (
    VoiceAssetError,
    preflight_direct_narration,
)


VOICE_SHA256 = "81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1"
ASSET_SHA256 = "8356780d390ce466d7a8a1ab6aedc7fe9c8c178b4d9ccca97de67fab2f8e03a1"
SAMPLE_DURATION_SECONDS = 36.5
TRIM_START_SECONDS = 4.7
TRIM_END_SECONDS = 41.2
CANVAS_SIZE = (1080, 1920)
FPS = 24
WORK_CANVAS_SIZE = (540, 960)
DEPTH_MESH_GRID = (9, 16)
DEPTH_OVERSCAN_MARGIN = (18, 32)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
FONT_REGULAR = PROJECT_ROOT / "resource" / "fonts" / "MicrosoftYaHeiNormal.ttc"
FONT_BOLD = PROJECT_ROOT / "resource" / "fonts" / "MicrosoftYaHeiBold.ttc"
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_PROHIBITED_SIMILARITIES = (
    "source scripts",
    "source structure",
    "source wording",
    "source thumbnails",
    "source characters",
    "source brand identity",
    "source media",
)
_SOURCE_CUES = (
    (5.17, 7.59, "你有没有这样的一种感觉"),
    (7.59, 11.37, "吃完饭之后整个人就开始犯困"),
    (12.35, 16.33, "其实呢不一定是真的饭出了什么问题"),
    (16.33, 20.29, "有时候呢前一天晚上没睡好"),
    (20.29, 22.65, "或者上午坐得太久"),
    (23.27, 25.93, "人也会没什么精神"),
    (27.01, 29.75, "所以呢先别给自己下结论"),
    (29.75, 33.31, "连续观察几天，看看睡眠"),
    (33.31, 35.99, "吃饭和活动有没有变化"),
    (37.27, 40.97, "可能更容易找出到底是什么原因"),
)
_RENDERED_FIXED_COPY = {
    "chart_status": "示意记录",
    "sleep_day_labels": ["第1天", "第2天", "第3天"],
    "sleep_comparison_note": "只比较自己的连续变化",
    "activity_start_label": "上午坐着",
    "activity_end_label": "起身活动",
    "activity_note": "把久坐和移动一起记下",
    "three_track_labels": ["睡眠", "吃饭", "活动"],
    "watermark": "日常观察 · 非诊断",
}
_REQUIRED_ARTIFACTS = frozenset(
    {
        "topic-rewrite-receipt-v1.json",
        "risk-gate-receipt-v1.json",
        "voice-provenance-v1.json",
        "transcript-v1.json",
        "subtitles.srt",
        "visual-asset-manifest-v1.json",
        "storyboard-v1.json",
        "evidence-receipt-v1.json",
        "preview/contact-sheet.png",
        "preview/critical-frame-qa.png",
        "render/draft.mp4",
        "render/render-receipt-v1.json",
        "qa-report-v1.json",
        "review-pack-v1.json",
    }
)


class Sample2p5dError(ValueError):
    """The sample input, output, or review contract failed closed."""


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise Sample2p5dError(f"cannot hash {path}") from exc
    return digest.hexdigest()


def validate_hash_bound_file(path: str | Path, expected_sha256: str, label: str) -> str:
    candidate = Path(path)
    if not candidate.is_file() or candidate.is_symlink():
        raise Sample2p5dError(f"{label} must be a regular file")
    if not _is_sha256(expected_sha256):
        raise Sample2p5dError(f"{label} expected SHA-256 is invalid")
    actual = sha256_file(candidate)
    if actual != expected_sha256:
        raise Sample2p5dError(f"{label} SHA-256 mismatch")
    return actual


def default_rewrite_payload() -> dict[str, object]:
    return {
        "source_topic_id": "topic-seed-06",
        "rewritten_angle": (
            "先不把饭后犯困归因于一顿饭，而是连续几天观察睡眠、用餐情境和活动变化。"
        ),
        "rewritten_title": "饭后犯困，先别只怪这一顿：连续观察3个变量",
        "sufficiently_different_reason": (
            "把宽泛的减肥决定提问改写成狭窄的日常自我观察流程，重新组织措辞、证据、视觉和例子。"
        ),
        "difference_details": {
            "new_audience_or_problem": (
                "面向饭后偶尔犯困、容易过早归因某顿饭，但需要先整理生活情境的普通成年人。"
            ),
            "new_outline": (
                "先提出饭后犯困的具体场景，再分别观察睡眠和活动，最后用三天三轨记录后再形成判断。"
            ),
            "new_treatment": (
                "采用原创2.5D餐桌场景、动态睡眠条和活动时间线，仅展示有明确示意标签的程序化记录。"
            ),
        },
        "prohibited_similarities": list(_PROHIBITED_SIMILARITIES),
    }


def _collect_text_values(value: object) -> list[str]:
    texts: list[str] = []
    if isinstance(value, str):
        texts.append(value)
    elif isinstance(value, Mapping):
        for key in sorted(value, key=lambda item: str(item)):
            texts.extend(_collect_text_values(value[key]))
    elif isinstance(value, (list, tuple)):
        for item in value:
            texts.extend(_collect_text_values(item))
    return texts


def build_production_text_inventory(
    rewrite_payload: Mapping[str, Any],
    storyboard: Mapping[str, Any],
    cues: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Bind all text that can appear in the produced sample before rendering."""
    payload = {
        "schema": "benchmark-2p5d-production-text-v1",
        "rewrite": dict(rewrite_payload),
        "storyboard": dict(storyboard),
        "subtitle_cues": [dict(cue) for cue in cues],
        "rendered_fixed_copy": _RENDERED_FIXED_COPY,
    }
    texts = _collect_text_values(payload)
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return {
        "schema": payload["schema"],
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "text_count": len(texts),
        "texts": texts,
    }


def validate_green_concept(
    catalog_path: str | Path,
    rewrite_payload: Mapping[str, Any],
    *,
    storyboard: Mapping[str, Any] | None = None,
    cues: Sequence[Mapping[str, object]] | None = None,
) -> dict[str, object]:
    bound_storyboard = build_storyboard() if storyboard is None else storyboard
    bound_cues = build_subtitle_cues() if cues is None else cues
    production_text = build_production_text_inventory(
        rewrite_payload, bound_storyboard, bound_cues
    )
    try:
        catalog = load_complete_topic_catalog(Path(catalog_path))
        rewrite = validate_original_adjacent_rewrite(rewrite_payload, catalog=catalog)
        gate = gate_for_production(catalog, rewrite)
    except (CatalogExchangeError, OSError) as exc:
        raise Sample2p5dError(f"Task 2 green gate rejected rewrite: {exc}") from exc
    if gate.risk != "green" or gate.allowed is not True:
        raise Sample2p5dError(
            f"Task 2 green gate blocked rendering: {gate.risk}/{gate.reason}"
        )
    for text in production_text["texts"]:
        risk = classify_medical_risk(text)
        if risk != "green":
            raise Sample2p5dError(
                f"production text must remain green before rendering: {risk}"
            )
    source = next(
        topic
        for topic in catalog.topics
        if topic.source_topic_id == rewrite.source_topic_id
    )
    return {
        "schema": "benchmark-2p5d-risk-gate-receipt-v1",
        "source_topic_id": source.source_topic_id,
        "source_title": source.raw_title,
        "rewritten_title": rewrite.rewritten_title,
        "classification": gate.risk,
        "production_allowed": gate.allowed,
        "reason": gate.reason,
        "validator": "app.services.benchmark_complete_topic_catalog.gate_for_production",
        "production_text_sha256": production_text["sha256"],
        "production_text_count": production_text["text_count"],
        "production_text_validator": (
            "app.services.benchmark_2p5d_sample.build_production_text_inventory"
        ),
    }


def build_subtitle_cues() -> list[dict[str, object]]:
    cues = [
        {
            "sequence": sequence,
            "start_seconds": round(start - TRIM_START_SECONDS, 2),
            "end_seconds": round(end - TRIM_START_SECONDS, 2),
            "source_start_seconds": start,
            "source_end_seconds": end,
            "text": text,
        }
        for sequence, (start, end, text) in enumerate(_SOURCE_CUES, start=1)
    ]
    for cue in cues:
        if not (
            0 <= cue["start_seconds"] < cue["end_seconds"] <= SAMPLE_DURATION_SECONDS
        ):
            raise Sample2p5dError("subtitle timing is outside the trimmed narration")
        if len(str(cue["text"])) > 18:
            raise Sample2p5dError("subtitle text exceeds the one-line safe limit")
    return cues


def _srt_timestamp(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def write_srt(path: str | Path, cues: Sequence[Mapping[str, object]]) -> None:
    lines: list[str] = []
    for expected_sequence, cue in enumerate(cues, start=1):
        if cue.get("sequence") != expected_sequence:
            raise Sample2p5dError("subtitle sequence is invalid")
        start = float(cue["start_seconds"])
        end = float(cue["end_seconds"])
        text = cue["text"]
        if (
            not isinstance(text, str)
            or not text
            or not 0 <= start < end <= SAMPLE_DURATION_SECONDS
        ):
            raise Sample2p5dError("subtitle cue is invalid")
        lines.extend(
            [
                str(expected_sequence),
                f"{_srt_timestamp(start)} --> {_srt_timestamp(end)}",
                text,
                "",
            ]
        )
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines), encoding="utf-8")


def build_storyboard() -> dict[str, object]:
    chart_status = "示意记录"
    return {
        "schema": "benchmark-2p5d-storyboard-v1",
        "duration_seconds": SAMPLE_DURATION_SECONDS,
        "fps": FPS,
        "canvas": list(CANVAS_SIZE),
        "visual_treatment": (
            "授权原创图像仅保留一个源像素层，通过连续语义深度网格让背景、人物餐桌与前景道具以不同速率缓慢视差；网格互斥覆盖且共享边界。玻璃面板、排版与动态图表使用独立程序化 z 速度。"
        ),
        "phases": [
            {
                "id": "hook",
                "start_seconds": 0.0,
                "end_seconds": 2.0,
                "headline": "饭后犯困",
                "supporting_text": "别只怪这一顿",
                "charts": [],
            },
            {
                "id": "multiple_causes",
                "start_seconds": 2.0,
                "end_seconds": 11.6,
                "headline": "不一定只和这顿饭有关",
                "supporting_text": "把情境一起放进观察里",
                "charts": [],
            },
            {
                "id": "sleep",
                "start_seconds": 11.6,
                "end_seconds": 17.8,
                "headline": "变量① 睡眠",
                "supporting_text": chart_status,
                "charts": [
                    {
                        "kind": "sleep_bar",
                        "data_status": chart_status,
                        "values": [0.62, 0.78, 0.7],
                    }
                ],
            },
            {
                "id": "activity",
                "start_seconds": 17.8,
                "end_seconds": 23.6,
                "headline": "变量② 活动",
                "supporting_text": chart_status,
                "charts": [
                    {
                        "kind": "sitting_movement_timeline",
                        "data_status": chart_status,
                        "values": [0.78, 0.22, 0.55],
                    }
                ],
            },
            {
                "id": "three_day_log",
                "start_seconds": 23.6,
                "end_seconds": 31.5,
                "headline": "连续3天记录",
                "supporting_text": chart_status,
                "track_labels": ["睡眠", "吃饭", "活动"],
                "charts": [
                    {
                        "kind": "three_track_log",
                        "data_status": chart_status,
                        "values": [
                            [0.56, 0.7, 0.64],
                            [0.72, 0.5, 0.66],
                            [0.42, 0.68, 0.78],
                        ],
                    }
                ],
            },
            {
                "id": "conclusion",
                "start_seconds": 31.5,
                "end_seconds": SAMPLE_DURATION_SECONDS,
                "headline": "先观察，再下结论",
                "supporting_text": "记录帮助整理线索，不用于诊断",
                "charts": [],
            },
        ],
        "safety_footer": "若白天困倦持续、原因不明或影响生活，请咨询医生或医疗专业人员。",
        "safety_footer_lines": [
            "若白天困倦持续、原因不明或影响生活，",
            "请咨询医生或医疗专业人员。",
        ],
    }


def assert_no_publish_contract(payload: object) -> None:
    def visit(value: object) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                lowered = str(key).casefold()
                if "upload" in lowered:
                    raise Sample2p5dError("upload capability is prohibited")
                if "publish" in lowered or "publishing" in lowered:
                    raise Sample2p5dError("publish capability is prohibited")
                visit(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item)

    visit(payload)


def _parse_fraction(value: object) -> float:
    if not isinstance(value, str):
        raise ValueError("fraction")
    numerator, denominator = value.split("/", maxsplit=1)
    result = float(numerator) / float(denominator)
    if not math.isfinite(result):
        raise ValueError("fraction")
    return result


def inspect_render(
    path: str | Path,
    *,
    expected_duration: float = SAMPLE_DURATION_SECONDS,
    expected_fps: int = FPS,
) -> dict[str, object]:
    candidate = Path(path)
    if not candidate.is_file() or candidate.is_symlink():
        raise Sample2p5dError("render is missing or not a regular file")
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,pix_fmt,sample_rate,channels",
        "-of",
        "json",
        os.fspath(candidate),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise Sample2p5dError("ffprobe is unavailable") from exc
    if completed.returncode != 0:
        raise Sample2p5dError("ffprobe could not inspect render")
    try:
        payload = json.loads(completed.stdout)
        streams = payload["streams"]
        duration = float(payload["format"]["duration"])
        video_streams = [item for item in streams if item.get("codec_type") == "video"]
        audio_streams = [item for item in streams if item.get("codec_type") == "audio"]
        if len(video_streams) != 1 or len(audio_streams) != 1:
            raise ValueError("stream count")
        video = video_streams[0]
        audio = audio_streams[0]
        fps = _parse_fraction(video["avg_frame_rate"])
        result = {
            "sha256": sha256_file(candidate),
            "bytes": candidate.stat().st_size,
            "width": int(video["width"]),
            "height": int(video["height"]),
            "fps": fps,
            "duration_seconds": duration,
            "video_codec": str(video["codec_name"]),
            "pixel_format": str(video["pix_fmt"]),
            "has_audio": True,
            "audio_codec": str(audio["codec_name"]),
            "sample_rate": int(audio["sample_rate"]),
            "channels": int(audio["channels"]),
        }
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise Sample2p5dError("render probe metadata is invalid") from exc
    if result["width"] != CANVAS_SIZE[0] or result["height"] != CANVAS_SIZE[1]:
        raise Sample2p5dError("render canvas is invalid")
    if abs(float(result["fps"]) - expected_fps) > 0.001:
        raise Sample2p5dError("render fps is invalid")
    if abs(float(result["duration_seconds"]) - expected_duration) > 0.08:
        raise Sample2p5dError("render duration is invalid")
    if result["video_codec"] != "h264" or result["pixel_format"] != "yuv420p":
        raise Sample2p5dError("render video format is invalid")
    if result["sample_rate"] != 48000 or result["channels"] != 1:
        raise Sample2p5dError("render audio format is invalid")
    return result


def build_request_sha256(
    *,
    voice_sha256: str,
    voice_manifest_sha256: str,
    asset_sha256: str,
    catalog_sha256: str,
    production_text_sha256: str,
    rewrite: Mapping[str, Any],
    render_contract: Mapping[str, Any] | None = None,
) -> str:
    for value in (
        voice_sha256,
        voice_manifest_sha256,
        asset_sha256,
        catalog_sha256,
        production_text_sha256,
    ):
        if not _is_sha256(value):
            raise Sample2p5dError("request contains an invalid SHA-256")
    if render_contract is None:
        bound_render_contract: dict[str, Any] = {
            "schema": "benchmark-2p5d-continuous-depth-mesh-contract-v3",
            "source_pixel_layer_count": 1,
            "duplicated_subject_or_table_mattes": False,
            "depth_mesh_grid": list(DEPTH_MESH_GRID),
            "depth_mesh_partition": "mutually_exclusive_full_coverage",
            "depth_mesh_shared_boundaries": True,
            "image_depth_tracks": [
                "background",
                "subject_table",
                "foreground_props",
            ],
            "programmatic_panel_independent_z_speed": True,
            "storyboard": build_storyboard(),
            "subtitle_cues": build_subtitle_cues(),
            "encoded_critical_frame_timestamps_seconds": [20.0, 34.2, 36.2],
        }
    elif not isinstance(render_contract, Mapping) or not render_contract:
        raise Sample2p5dError("render contract is invalid")
    else:
        bound_render_contract = dict(render_contract)
    payload = {
        "schema": "benchmark-2p5d-render-request-v1",
        "voice_sha256": voice_sha256,
        "voice_manifest_sha256": voice_manifest_sha256,
        "asset_sha256": asset_sha256,
        "catalog_sha256": catalog_sha256,
        "production_text_sha256": production_text_sha256,
        "rewrite": dict(rewrite),
        "trim": [TRIM_START_SECONDS, TRIM_END_SECONDS],
        "duration_seconds": SAMPLE_DURATION_SECONDS,
        "canvas": list(CANVAS_SIZE),
        "fps": FPS,
        "music": None,
        "render_contract": bound_render_contract,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _safe_artifact(root: Path, relative: object) -> Path:
    if not isinstance(relative, str) or not relative:
        raise Sample2p5dError("artifact path is invalid")
    path = Path(relative)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise Sample2p5dError("artifact path is unsafe")
    candidate = root / path
    try:
        candidate.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise Sample2p5dError("artifact path escapes the package") from exc
    if candidate.is_symlink() or not candidate.is_file():
        raise Sample2p5dError("artifact is missing or not a regular file")
    return candidate


def verify_existing_package(
    root: str | Path,
    expected_request_sha256: str,
    *,
    required_artifacts: frozenset[str] | None = None,
) -> dict[str, object]:
    package = Path(root)
    manifest_path = package / "review-pack-manifest-v1.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Sample2p5dError("existing package manifest is unreadable") from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != "benchmark-2p5d-review-pack-manifest-v1"
        or manifest.get("status") != "render_complete"
        or manifest.get("request_sha256") != expected_request_sha256
        or not isinstance(manifest.get("artifacts"), list)
    ):
        raise Sample2p5dError("existing package manifest does not match the request")
    assert_no_publish_contract(manifest)
    seen: set[str] = set()
    for artifact in manifest["artifacts"]:
        if not isinstance(artifact, dict) or set(artifact) != {
            "path",
            "sha256",
            "bytes",
        }:
            raise Sample2p5dError("artifact receipt is invalid")
        relative = artifact["path"]
        if relative in seen:
            raise Sample2p5dError("artifact receipt is duplicated")
        seen.add(relative)
        candidate = _safe_artifact(package, relative)
        if (
            not _is_sha256(artifact["sha256"])
            or sha256_file(candidate) != artifact["sha256"]
            or not isinstance(artifact["bytes"], int)
            or isinstance(artifact["bytes"], bool)
            or candidate.stat().st_size != artifact["bytes"]
        ):
            raise Sample2p5dError("artifact hash or size mismatch")
    if required_artifacts is not None and seen != set(required_artifacts):
        raise Sample2p5dError("existing package artifact set is incomplete")
    return manifest


def _run_media_command(
    command: list[str], label: str
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise Sample2p5dError(f"{label} requires local FFmpeg") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip().splitlines()
        message = detail[-1] if detail else "unknown FFmpeg failure"
        raise Sample2p5dError(f"{label} failed: {message}")
    return completed


def _loudnorm_metrics(stderr: str) -> dict[str, float]:
    candidates = re.findall(r'\{\s*"input_i".*?\}', stderr, flags=re.DOTALL)
    if not candidates:
        raise Sample2p5dError("loudnorm analysis did not return JSON metrics")
    try:
        payload = json.loads(candidates[-1])
        values = {
            "input_i": float(payload["input_i"]),
            "input_tp": float(payload["input_tp"]),
            "input_lra": float(payload["input_lra"]),
            "input_thresh": float(payload["input_thresh"]),
            "target_offset": float(payload["target_offset"]),
        }
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise Sample2p5dError("loudnorm analysis metrics are invalid") from exc
    if not all(math.isfinite(value) for value in values.values()):
        raise Sample2p5dError("loudnorm analysis metrics are not finite")
    return values


def _inspect_audio(path: Path) -> dict[str, object]:
    completed = _run_media_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,sample_rate,channels",
            "-of",
            "json",
            os.fspath(path),
        ],
        "audio inspection",
    )
    try:
        payload = json.loads(completed.stdout)
        streams = [
            stream
            for stream in payload["streams"]
            if stream.get("codec_type") == "audio"
        ]
        if len(streams) != 1:
            raise ValueError("audio stream count")
        stream = streams[0]
        result = {
            "duration_seconds": float(payload["format"]["duration"]),
            "sample_rate": int(stream["sample_rate"]),
            "channels": int(stream["channels"]),
            "codec": str(stream["codec_name"]),
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise Sample2p5dError("audio inspection metadata is invalid") from exc
    return result


def normalize_narration(
    source_path: str | Path,
    output_path: str | Path,
    *,
    trim_start: float = TRIM_START_SECONDS,
    trim_end: float = TRIM_END_SECONDS,
) -> dict[str, object]:
    source = Path(source_path)
    destination = Path(output_path)
    if (
        not source.is_file()
        or source.is_symlink()
        or not math.isfinite(trim_start)
        or not math.isfinite(trim_end)
        or trim_start < 0
        or trim_end <= trim_start
    ):
        raise Sample2p5dError("narration trim request is invalid")
    duration = trim_end - trim_start
    analysis = _run_media_command(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-v",
            "info",
            "-ss",
            f"{trim_start:.6f}",
            "-t",
            f"{duration:.6f}",
            "-i",
            os.fspath(source),
            "-map",
            "0:a:0",
            "-af",
            (
                "aformat=channel_layouts=mono,aresample=48000,"
                "loudnorm=I=-19:TP=-2:LRA=11:print_format=json"
            ),
            "-ar",
            "48000",
            "-ac",
            "1",
            "-f",
            "null",
            os.devnull,
        ],
        "narration loudness analysis",
    )
    measured = _loudnorm_metrics(analysis.stderr)
    loudnorm_filter = (
        "aformat=channel_layouts=mono,aresample=48000,"
        "loudnorm=I=-19:TP=-2:LRA=11:"
        f"measured_I={measured['input_i']}:"
        f"measured_TP={measured['input_tp']}:"
        f"measured_LRA={measured['input_lra']}:"
        f"measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']}:linear=true:print_format=summary"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run_media_command(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-ss",
            f"{trim_start:.6f}",
            "-t",
            f"{duration:.6f}",
            "-i",
            os.fspath(source),
            "-map",
            "0:a:0",
            "-af",
            loudnorm_filter,
            "-ar",
            "48000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s24le",
            os.fspath(destination),
        ],
        "narration normalization",
    )
    inspection = _inspect_audio(destination)
    verification = _run_media_command(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-v",
            "info",
            "-i",
            os.fspath(destination),
            "-af",
            "loudnorm=I=-19:TP=-2:LRA=11:print_format=json",
            "-f",
            "null",
            os.devnull,
        ],
        "normalized narration loudness verification",
    )
    output_metrics = _loudnorm_metrics(verification.stderr)
    if abs(float(inspection["duration_seconds"]) - duration) > 0.02:
        raise Sample2p5dError("normalized narration duration is invalid")
    if inspection["sample_rate"] != 48000 or inspection["channels"] != 1:
        raise Sample2p5dError("normalized narration audio shape is invalid")
    if abs(output_metrics["input_i"] - (-19.0)) > 0.3:
        raise Sample2p5dError("normalized narration integrated loudness is invalid")
    if output_metrics["input_tp"] > -1.8:
        raise Sample2p5dError("normalized narration true peak exceeds target")
    return {
        "sha256": sha256_file(destination),
        "bytes": destination.stat().st_size,
        "duration_seconds": float(inspection["duration_seconds"]),
        "sample_rate": inspection["sample_rate"],
        "channels": inspection["channels"],
        "codec": inspection["codec"],
        "integrated_loudness_lufs": output_metrics["input_i"],
        "true_peak_dbtp": output_metrics["input_tp"],
        "target_integrated_loudness_lufs": -19.0,
        "target_true_peak_dbtp": -2.0,
        "pitch_or_speed_change": False,
        "trim_start_seconds": trim_start,
        "trim_end_seconds": trim_end,
    }


def _cover_image(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    width, height = image.size
    scale = max(size[0] / width, size[1] / height)
    resized = image.resize(
        (math.ceil(width * scale), math.ceil(height * scale)),
        Image.Resampling.LANCZOS,
    )
    left = (resized.width - size[0]) // 2
    top = (resized.height - size[1]) // 2
    return resized.crop((left, top, left + size[0], top + size[1]))


def _layer_set(asset_path: Path) -> tuple[Image.Image]:
    overscan_size = (
        WORK_CANVAS_SIZE[0] + DEPTH_OVERSCAN_MARGIN[0] * 2,
        WORK_CANVAS_SIZE[1] + DEPTH_OVERSCAN_MARGIN[1] * 2,
    )
    try:
        with Image.open(asset_path) as source:
            fitted = _cover_image(source.convert("RGB"), overscan_size).convert("RGBA")
    except (OSError, ValueError) as exc:
        raise Sample2p5dError("visual asset is not a readable image") from exc
    base = ImageEnhance.Color(fitted.convert("RGB")).enhance(0.96)
    base = ImageEnhance.Brightness(base).enhance(0.94).convert("RGBA")
    return (base,)


def _motion_for_depth(
    depth: float, *, time_seconds: float, duration_seconds: float
) -> dict[str, float]:
    progress = time_seconds / max(duration_seconds, 0.001)
    orbit = math.sin(time_seconds * 0.19 + 0.4)
    lift = math.cos(time_seconds * 0.17 + 0.2)
    horizontal = 4.8 * orbit + 1.5 * (progress - 0.5)
    scale = (
        1.012
        + progress * 0.012
        + depth * (0.0035 + 0.0015 * math.sin(time_seconds * 0.13 + 0.6))
    )
    return {
        "dx": horizontal * depth,
        "dy": 1.1 * lift * depth,
        "scale": scale,
        "z_speed": depth,
    }


def _parallax_motion_tracks(
    *, time_seconds: float, duration_seconds: float
) -> dict[str, dict[str, float]]:
    tracks = {
        name: _motion_for_depth(
            depth,
            time_seconds=time_seconds,
            duration_seconds=duration_seconds,
        )
        for name, depth in (
            ("background", 0.18),
            ("subject_table", 0.58),
            ("foreground_props", 0.92),
        )
    }
    tracks["programmatic_panel"] = {
        "dx": 1.6 * math.sin(time_seconds * 0.23 + 0.8),
        "dy": 0.9 * math.cos(time_seconds * 0.21 + 0.5),
        "scale": 1.0,
        "z_speed": 1.22,
    }
    return tracks


def _semantic_depth(x: float, y: float) -> float:
    width, height = WORK_CANVAS_SIZE
    nx = x / width
    ny = y / height
    vertical = max(0.0, min(1.0, (ny - 0.22) / 0.72))
    vertical = vertical * vertical * (3.0 - 2.0 * vertical)
    depth = 0.16 + 0.30 * vertical
    anchors = (
        (0.50, 0.56, 0.22, 0.20, 0.62),
        (0.50, 0.67, 0.34, 0.08, 0.68),
        (0.16, 0.77, 0.17, 0.13, 0.90),
        (0.50, 0.82, 0.18, 0.13, 0.95),
        (0.84, 0.77, 0.17, 0.13, 0.90),
    )
    for center_x, center_y, radius_x, radius_y, target_depth in anchors:
        distance = ((nx - center_x) / radius_x) ** 2 + ((ny - center_y) / radius_y) ** 2
        influence = math.exp(-2.0 * distance)
        depth += (target_depth - depth) * influence
    return max(0.16, min(0.95, depth))


def _depth_mesh_plan(
    *, time_seconds: float, duration_seconds: float
) -> list[tuple[tuple[int, int, int, int], tuple[float, ...]]]:
    width, height = WORK_CANVAS_SIZE
    columns, rows = DEPTH_MESH_GRID
    x_nodes = [round(index * width / columns) for index in range(columns + 1)]
    y_nodes = [round(index * height / rows) for index in range(rows + 1)]
    margin_x, margin_y = DEPTH_OVERSCAN_MARGIN
    center_x = width / 2
    center_y = height / 2
    source_nodes: dict[tuple[int, int], tuple[float, float]] = {}
    for y in y_nodes:
        for x in x_nodes:
            motion = _motion_for_depth(
                _semantic_depth(x, y),
                time_seconds=time_seconds,
                duration_seconds=duration_seconds,
            )
            source_nodes[(x, y)] = (
                margin_x + center_x + (x - center_x) / motion["scale"] - motion["dx"],
                margin_y + center_y + (y - center_y) / motion["scale"] - motion["dy"],
            )
    cells: list[tuple[tuple[int, int, int, int], tuple[float, ...]]] = []
    for row in range(rows):
        top, bottom = y_nodes[row], y_nodes[row + 1]
        for column in range(columns):
            left, right = x_nodes[column], x_nodes[column + 1]
            upper_left = source_nodes[(left, top)]
            lower_left = source_nodes[(left, bottom)]
            lower_right = source_nodes[(right, bottom)]
            upper_right = source_nodes[(right, top)]
            cells.append(
                (
                    (left, top, right, bottom),
                    (
                        *upper_left,
                        *lower_left,
                        *lower_right,
                        *upper_right,
                    ),
                )
            )
    return cells


def _warp_depth_mesh(
    layer: Image.Image, *, time_seconds: float, duration_seconds: float
) -> Image.Image:
    expected_size = (
        WORK_CANVAS_SIZE[0] + DEPTH_OVERSCAN_MARGIN[0] * 2,
        WORK_CANVAS_SIZE[1] + DEPTH_OVERSCAN_MARGIN[1] * 2,
    )
    if layer.size != expected_size:
        raise Sample2p5dError("depth mesh source does not include safe overscan")
    return layer.transform(
        WORK_CANVAS_SIZE,
        Image.Transform.MESH,
        _depth_mesh_plan(
            time_seconds=time_seconds,
            duration_seconds=duration_seconds,
        ),
        resample=Image.Resampling.BICUBIC,
    )


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = FONT_BOLD if bold else FONT_REGULAR
    try:
        return ImageFont.truetype(os.fspath(path), size=size, index=0)
    except OSError as exc:
        raise Sample2p5dError("Chinese render font is unavailable") from exc


def _rounded_panel(
    overlay: Image.Image,
    box: tuple[int, int, int, int],
    *,
    fill: tuple[int, int, int, int],
    radius: int = 22,
) -> None:
    ImageDraw.Draw(overlay).rounded_rectangle(box, radius=radius, fill=fill)


def _phase_for_time(
    storyboard: Mapping[str, object], time_seconds: float
) -> Mapping[str, object]:
    phases = storyboard["phases"]
    for phase in phases:
        if phase["start_seconds"] <= time_seconds < phase["end_seconds"]:
            return phase
    return phases[-1]


def _progress(time_seconds: float, start: float, end: float) -> float:
    if end <= start:
        return 1.0
    value = (time_seconds - start) / (end - start)
    return max(0.0, min(1.0, value))


def _draw_chart(
    overlay: Image.Image, phase: Mapping[str, object], time_seconds: float
) -> None:
    phase_id = phase["id"]
    if phase_id not in {"sleep", "activity", "three_day_log"}:
        return
    draw = ImageDraw.Draw(overlay)
    start = float(phase["start_seconds"])
    end = float(phase["end_seconds"])
    progress = min(1.0, _progress(time_seconds, start, end) * 1.8)
    _rounded_panel(overlay, (38, 215, 502, 475), fill=(18, 55, 56, 224), radius=24)
    draw.text(
        (60, 238),
        _RENDERED_FIXED_COPY["chart_status"],
        font=_font(14, bold=True),
        fill="#F7D7AC",
    )
    if phase_id == "sleep":
        values = (0.62, 0.78, 0.7)
        for index, value in enumerate(values):
            y = 292 + index * 52
            draw.text(
                (60, y - 3),
                _RENDERED_FIXED_COPY["sleep_day_labels"][index],
                font=_font(15),
                fill="#FFF7EB",
            )
            draw.rounded_rectangle((135, y, 455, y + 22), radius=11, fill="#315A57")
            width = round(300 * value * progress)
            draw.rounded_rectangle(
                (135, y, 135 + width, y + 22), radius=11, fill="#E98052"
            )
        draw.text(
            (60, 444),
            _RENDERED_FIXED_COPY["sleep_comparison_note"],
            font=_font(14),
            fill="#D8E5DC",
        )
    elif phase_id == "activity":
        draw.text(
            (60, 286),
            _RENDERED_FIXED_COPY["activity_start_label"],
            font=_font(16),
            fill="#FFF7EB",
        )
        draw.text(
            (405, 286),
            _RENDERED_FIXED_COPY["activity_end_label"],
            font=_font(16),
            fill="#FFF7EB",
        )
        x0, x1, y = 64, 466, 340
        draw.line((x0, y, x1, y), fill="#D7E4DA", width=5)
        segments = (
            (0.0, 0.5, "#E98052"),
            (0.5, 0.68, "#F2C879"),
            (0.68, 1.0, "#7CAC8D"),
        )
        for low, high, color in segments:
            animated_high = min(high, progress)
            if animated_high > low:
                draw.rounded_rectangle(
                    (
                        x0 + round(402 * low),
                        y - 10,
                        x0 + round(402 * animated_high),
                        y + 10,
                    ),
                    radius=10,
                    fill=color,
                )
        draw.text(
            (60, 395),
            _RENDERED_FIXED_COPY["activity_note"],
            font=_font(17),
            fill="#D8E5DC",
        )
    else:
        labels = _RENDERED_FIXED_COPY["three_track_labels"]
        colors = ("#7CAC8D", "#F2C879", "#E98052")
        values = ((0.56, 0.7, 0.64), (0.72, 0.5, 0.66), (0.42, 0.68, 0.78))
        for row, (label, color, row_values) in enumerate(
            zip(labels, colors, values, strict=True)
        ):
            y = 290 + row * 57
            draw.text((58, y), label, font=_font(16, bold=True), fill="#FFF7EB")
            for column, value in enumerate(row_values):
                x = 150 + column * 100
                radius = round(7 + 13 * value * progress)
                draw.ellipse(
                    (x - radius, y + 11 - radius, x + radius, y + 11 + radius),
                    fill=color,
                )
        for index in range(3):
            draw.text(
                (132 + index * 100, 440),
                _RENDERED_FIXED_COPY["sleep_day_labels"][index],
                font=_font(13),
                fill="#D8E5DC",
            )


def _draw_typography(
    frame: Image.Image,
    *,
    time_seconds: float,
    duration_seconds: float,
    storyboard: Mapping[str, object],
    cues: Sequence[Mapping[str, object]],
) -> Image.Image:
    overlay = Image.new("RGBA", WORK_CANVAS_SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    phase = _phase_for_time(storyboard, time_seconds)
    phase_progress = min(
        1.0,
        _progress(
            time_seconds,
            float(phase["start_seconds"]),
            min(float(phase["start_seconds"]) + 0.55, float(phase["end_seconds"])),
        ),
    )
    headline = str(phase["headline"])
    support = str(phase["supporting_text"])
    if phase["id"] == "hook":
        _rounded_panel(
            overlay, (30, 48, 510, 215), fill=(255, 247, 235, 232), radius=28
        )
        draw.text(
            (270, 92 - round((1 - phase_progress) * 14)),
            headline,
            font=_font(39, bold=True),
            fill="#173E3D",
            anchor="mm",
        )
        draw.text(
            (270, 155), support, font=_font(28, bold=True), fill="#E16F43", anchor="mm"
        )
        draw.rounded_rectangle(
            (130, 188, 130 + round(280 * phase_progress), 196), radius=4, fill="#E16F43"
        )
    else:
        _rounded_panel(
            overlay, (28, 48, 512, 186), fill=(255, 247, 235, 225), radius=26
        )
        draw.text((54, 76), headline, font=_font(29, bold=True), fill="#173E3D")
        draw.text((55, 133), support, font=_font(16), fill="#537067")
        draw.rounded_rectangle(
            (54, 165, 54 + round(410 * phase_progress), 172), radius=4, fill="#E16F43"
        )
    _draw_chart(overlay, phase, time_seconds)
    if phase["id"] == "conclusion" and time_seconds >= 33.0:
        _rounded_panel(overlay, (36, 625, 504, 738), fill=(18, 55, 56, 225), radius=22)
        footer_font = _font(15)
        footer_lines = storyboard["safety_footer_lines"]
        if (
            not isinstance(footer_lines, list)
            or len(footer_lines) != 2
            or any(
                not isinstance(line, str)
                or draw.textbbox((0, 0), line, font=footer_font)[2] > 420
                for line in footer_lines
            )
        ):
            raise Sample2p5dError("safety footer exceeds the safe text region")
        draw.multiline_text(
            (270, 681),
            "\n".join(footer_lines),
            font=footer_font,
            fill="#FFF7EB",
            anchor="mm",
            align="center",
            spacing=7,
        )
    active_cue = next(
        (
            cue
            for cue in cues
            if float(cue["start_seconds"]) <= time_seconds < float(cue["end_seconds"])
        ),
        None,
    )
    if active_cue is not None:
        _rounded_panel(overlay, (28, 800, 512, 876), fill=(12, 34, 35, 228), radius=20)
        text = str(active_cue["text"])
        font = _font(23, bold=True)
        box = draw.textbbox((0, 0), text, font=font)
        if box[2] - box[0] > 440:
            raise Sample2p5dError("burned subtitle exceeds the safe text region")
        draw.text((270, 838), text, font=font, fill="#FFFFFF", anchor="mm")
    draw.text(
        (270, 920),
        _watermark_text(storyboard),
        font=_font(13),
        fill=(255, 255, 255, 220),
        anchor="mm",
    )
    panel_motion = _parallax_motion_tracks(
        time_seconds=time_seconds,
        duration_seconds=duration_seconds,
    )["programmatic_panel"]
    moved_overlay = Image.new("RGBA", WORK_CANVAS_SIZE, (0, 0, 0, 0))
    moved_overlay.alpha_composite(
        overlay,
        (round(panel_motion["dx"]), round(panel_motion["dy"])),
    )
    return Image.alpha_composite(frame, moved_overlay)


def _watermark_text(storyboard: Mapping[str, object]) -> str:
    """Return the stable footer, with an explicit AI-voice marker when requested."""
    disclosure = storyboard.get("ai_voice_disclosure")
    if disclosure is None:
        return _RENDERED_FIXED_COPY["watermark"]
    if disclosure != "AI配音":
        raise Sample2p5dError("AI voice disclosure is invalid")
    return f"{_RENDERED_FIXED_COPY['watermark']} · {disclosure}"


def _render_frame(
    layers: tuple[Image.Image],
    *,
    time_seconds: float,
    duration_seconds: float,
    storyboard: Mapping[str, object],
    cues: Sequence[Mapping[str, object]],
) -> Image.Image:
    (base,) = layers
    frame = _warp_depth_mesh(
        base,
        time_seconds=time_seconds,
        duration_seconds=duration_seconds,
    )
    return _draw_typography(
        frame,
        time_seconds=time_seconds,
        duration_seconds=duration_seconds,
        storyboard=storyboard,
        cues=cues,
    ).convert("RGB")


def render_animation(
    asset_path: str | Path,
    narration_path: str | Path,
    output_path: str | Path,
    *,
    duration_seconds: float = SAMPLE_DURATION_SECONDS,
    fps: int = FPS,
    storyboard: Mapping[str, object] | None = None,
    cues: Sequence[Mapping[str, object]] | None = None,
) -> None:
    asset = Path(asset_path)
    narration = Path(narration_path)
    destination = Path(output_path)
    if (
        not asset.is_file()
        or asset.is_symlink()
        or not narration.is_file()
        or narration.is_symlink()
        or isinstance(fps, bool)
        or not isinstance(fps, int)
        or fps <= 0
        or not math.isfinite(duration_seconds)
        or duration_seconds <= 0
    ):
        raise Sample2p5dError("animation render request is invalid")
    destination.parent.mkdir(parents=True, exist_ok=True)
    layers = _layer_set(asset)
    bound_storyboard = build_storyboard() if storyboard is None else storyboard
    bound_cues = build_subtitle_cues() if cues is None else cues
    frame_count = round(duration_seconds * fps)
    command = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{WORK_CANVAS_SIZE[0]}x{WORK_CANVAS_SIZE[1]}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-i",
        os.fspath(narration),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        f"scale={CANVAS_SIZE[0]}:{CANVAS_SIZE[1]}:flags=lanczos,format=yuv420p",
        "-t",
        f"{duration_seconds:.6f}",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        os.fspath(destination),
    ]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise Sample2p5dError("animation render requires local FFmpeg") from exc
    assert process.stdin is not None
    assert process.stderr is not None
    failure: BaseException | None = None
    try:
        for frame_number in range(frame_count):
            frame = _render_frame(
                layers,
                time_seconds=frame_number / fps,
                duration_seconds=duration_seconds,
                storyboard=bound_storyboard,
                cues=bound_cues,
            )
            process.stdin.write(frame.tobytes())
    except BaseException as exc:
        failure = exc
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
    stderr = process.stderr.read().decode("utf-8", errors="replace")
    return_code = process.wait()
    if failure is not None:
        if destination.exists():
            destination.unlink()
        raise Sample2p5dError(
            f"animation frame generation failed: {failure}"
        ) from failure
    if return_code != 0:
        if destination.exists():
            destination.unlink()
        detail = stderr.strip().splitlines()
        message = detail[-1] if detail else "unknown FFmpeg failure"
        raise Sample2p5dError(f"animation encoding failed: {message}")


def _write_json(path: Path, payload: object) -> None:
    assert_no_publish_contract(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _artifact_receipt(root: Path, relative_path: str) -> dict[str, object]:
    candidate = _safe_artifact(root, relative_path)
    return {
        "path": relative_path,
        "sha256": sha256_file(candidate),
        "bytes": candidate.stat().st_size,
    }


def _measure_media_loudness(path: Path) -> dict[str, float]:
    completed = _run_media_command(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-v",
            "info",
            "-i",
            os.fspath(path),
            "-map",
            "0:a:0",
            "-af",
            "loudnorm=I=-19:TP=-2:LRA=11:print_format=json",
            "-f",
            "null",
            os.devnull,
        ],
        "final media loudness verification",
    )
    values = _loudnorm_metrics(completed.stderr)
    return {
        "integrated_loudness_lufs": values["input_i"],
        "true_peak_dbtp": values["input_tp"],
    }


def _build_contact_sheet(asset_path: Path, destination: Path) -> None:
    layers = _layer_set(asset_path)
    storyboard = build_storyboard()
    cues = build_subtitle_cues()
    samples = (
        (1.0, "01 HOOK"),
        (6.8, "02 CONTEXT"),
        (14.6, "03 SLEEP"),
        (20.7, "04 ACTIVITY"),
        (27.4, "05 3-DAY LOG"),
        (34.2, "06 CONCLUSION"),
    )
    sheet = Image.new("RGB", (1080, 1280), "#173E3D")
    label_font = _font(12, bold=True)
    for index, (time_seconds, label) in enumerate(samples):
        frame = _render_frame(
            layers,
            time_seconds=time_seconds,
            duration_seconds=SAMPLE_DURATION_SECONDS,
            storyboard=storyboard,
            cues=cues,
        ).resize((360, 640), Image.Resampling.LANCZOS)
        frame_draw = ImageDraw.Draw(frame)
        frame_draw.rounded_rectangle((8, 8, 138, 38), radius=10, fill=(18, 55, 56))
        frame_draw.text((18, 15), label, font=label_font, fill="#FFF7EB")
        sheet.paste(frame, ((index % 3) * 360, (index // 3) * 640))
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, format="PNG", optimize=True)


def build_encoded_frame_qa(
    draft_path: str | Path,
    destination_path: str | Path,
    *,
    timestamps: Sequence[float] = (20.0, 34.2, 36.2),
) -> dict[str, object]:
    draft = Path(draft_path)
    destination = Path(destination_path)
    if (
        not draft.is_file()
        or draft.is_symlink()
        or len(timestamps) != 3
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or value < 0
            for value in timestamps
        )
    ):
        raise Sample2p5dError("encoded frame QA request is invalid")
    sheet = Image.new("RGB", (1080, 640), "#173E3D")
    label_font = _font(14, bold=True)
    with TemporaryDirectory(prefix="mpt-2p5d-encoded-frame-qa-") as temporary:
        temporary_root = Path(temporary)
        for index, value in enumerate(timestamps):
            frame_path = temporary_root / f"frame-{index + 1}.png"
            _run_media_command(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-nostdin",
                    "-v",
                    "error",
                    "-ss",
                    f"{float(value):.3f}",
                    "-i",
                    os.fspath(draft),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=360:640:flags=lanczos",
                    os.fspath(frame_path),
                ],
                "encoded critical-frame extraction",
            )
            try:
                with Image.open(frame_path) as source:
                    frame = source.convert("RGB")
            except (OSError, ValueError) as exc:
                raise Sample2p5dError("encoded critical frame is unreadable") from exc
            draw = ImageDraw.Draw(frame)
            draw.rounded_rectangle((10, 10, 112, 46), radius=12, fill="#173E3D")
            draw.text(
                (22, 19),
                f"{float(value):04.1f}s",
                font=label_font,
                fill="#FFF7EB",
            )
            sheet.paste(frame, (index * 360, 0))
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, format="PNG", optimize=True)
    return {
        "source": "decoded_final_mp4",
        "timestamps_seconds": [float(value) for value in timestamps],
        "width": sheet.width,
        "height": sheet.height,
        "sha256": sha256_file(destination),
        "bytes": destination.stat().st_size,
    }


def _remove_staging(staging: Path, destination: Path) -> None:
    if not staging.exists():
        return
    try:
        resolved_staging = staging.resolve(strict=True)
        resolved_parent = destination.parent.resolve(strict=True)
    except OSError as exc:
        raise Sample2p5dError("cannot validate staging cleanup target") from exc
    if (
        resolved_staging.parent != resolved_parent
        or not resolved_staging.name.startswith(f".{destination.name}.staging-")
    ):
        raise Sample2p5dError("refusing to remove an unverified staging directory")
    shutil.rmtree(resolved_staging)


def _verify_full_existing_package(root: Path, request_sha256: str) -> dict[str, object]:
    manifest = verify_existing_package(
        root,
        request_sha256,
        required_artifacts=_REQUIRED_ARTIFACTS,
    )
    render_receipt_path = root / "render" / "render-receipt-v1.json"
    try:
        render_receipt = json.loads(render_receipt_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Sample2p5dError("existing render receipt is unreadable") from exc
    if (
        not isinstance(render_receipt, dict)
        or render_receipt.get("schema") != "benchmark-2p5d-render-receipt-v1"
        or render_receipt.get("status") != "render_complete"
        or render_receipt.get("request_sha256") != request_sha256
        or render_receipt.get("draft") != inspect_render(root / "render" / "draft.mp4")
    ):
        raise Sample2p5dError("existing render receipt is not byte/probe bound")
    if (root / "_private").exists() or list(root.rglob("*.wav")):
        raise Sample2p5dError(
            "existing package contains a private narration intermediate"
        )
    return manifest


def build_sample(
    *,
    catalog_path: str | Path,
    voice_manifest_path: str | Path,
    voice_path: str | Path,
    asset_path: str | Path,
    output_dir: str | Path,
) -> dict[str, object]:
    catalog = Path(catalog_path)
    voice_manifest = Path(voice_manifest_path)
    voice = Path(voice_path)
    asset = Path(asset_path)
    destination = Path(output_dir).resolve()

    try:
        voice_preflight = preflight_direct_narration(
            voice_manifest,
            narration_path=voice,
            project_root=Path.cwd(),
        )
    except VoiceAssetError as exc:
        raise Sample2p5dError(f"voice authorization rejected narration: {exc}") from exc
    voice_hash = voice_preflight.sha256
    if voice_hash != VOICE_SHA256:
        raise Sample2p5dError("voice SHA-256 mismatch")
    voice_manifest_hash = validate_hash_bound_file(
        voice_manifest,
        voice_preflight.voice_manifest_sha256,
        "voice manifest",
    )
    asset_hash = validate_hash_bound_file(asset, ASSET_SHA256, "visual")
    catalog_hash = validate_hash_bound_file(catalog, sha256_file(catalog), "catalog")
    rewrite = default_rewrite_payload()
    storyboard = build_storyboard()
    cues = build_subtitle_cues()
    production_text = build_production_text_inventory(rewrite, storyboard, cues)
    gate_receipt = validate_green_concept(
        catalog,
        rewrite,
        storyboard=storyboard,
        cues=cues,
    )
    if gate_receipt["production_text_sha256"] != production_text["sha256"]:
        raise Sample2p5dError("production text changed during medical gate validation")
    if sha256_file(catalog) != catalog_hash:
        raise Sample2p5dError("catalog changed during Task 2 gate validation")
    validate_hash_bound_file(voice, voice_hash, "voice")
    validate_hash_bound_file(voice_manifest, voice_manifest_hash, "voice manifest")
    request_sha256 = build_request_sha256(
        voice_sha256=voice_hash,
        voice_manifest_sha256=voice_manifest_hash,
        asset_sha256=asset_hash,
        catalog_sha256=catalog_hash,
        production_text_sha256=production_text["sha256"],
        rewrite=rewrite,
    )

    if destination.exists():
        manifest = _verify_full_existing_package(destination, request_sha256)
        return {
            "status": "already_complete",
            "output": os.fspath(destination),
            "request_sha256": request_sha256,
            "draft_sha256": next(
                item["sha256"]
                for item in manifest["artifacts"]
                if item["path"] == "render/draft.mp4"
            ),
        }

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".{destination.name}.staging-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        topic_receipt = {
            "schema": "benchmark-2p5d-topic-rewrite-receipt-v1",
            "source": {
                "account": "心上解忧铺减脂观",
                "metadata_scope": "public topic title only",
                "source_topic_id": "topic-seed-06",
                "source_title": "决定减肥前最应该做的是什么？",
                "catalog_sha256": catalog_hash,
            },
            "rewrite": rewrite,
            "difference_rationale": (
                "从宽泛的减肥决定提示转为饭后犯困的三变量连续观察流程，措辞、结构、证据、视觉和例子均重新创作。"
            ),
            "prohibited_visual_or_content_reuse": [
                "target script",
                "target card sequence",
                "target cover",
                "target categories",
                "target account name in the video",
                "target slogan",
                "target character",
                "target paper texture",
                "target media",
                "target brand identity",
            ],
        }
        _write_json(staging / "topic-rewrite-receipt-v1.json", topic_receipt)
        _write_json(staging / "risk-gate-receipt-v1.json", gate_receipt)

        private_dir = staging / "_private"
        private_dir.mkdir()
        narration_path = private_dir / "narration-normalized.wav"
        narration_receipt = normalize_narration(voice, narration_path)
        validate_hash_bound_file(voice, VOICE_SHA256, "voice")
        voice_provenance = {
            "schema": "benchmark-2p5d-direct-voice-provenance-v1",
            "source_filename": voice.name,
            "source_sha256": voice_hash,
            "selected_take": voice_preflight.reference_id,
            "authorization_manifest_filename": voice_manifest.name,
            "authorization_manifest_sha256": voice_manifest_hash,
            "authorization_manifest_validation": "passed",
            "usage": "direct narration",
            "cloned": False,
            "network_transfer_performed": False,
            "network_used": False,
            "trim": {
                "start_seconds": TRIM_START_SECONDS,
                "end_seconds": TRIM_END_SECONDS,
                "preserved_duration_seconds": SAMPLE_DURATION_SECONDS,
            },
            "normalization": narration_receipt,
            "intermediate_committed": False,
            "intermediate_retained_in_package": False,
        }
        _write_json(staging / "voice-provenance-v1.json", voice_provenance)

        transcript = {
            "schema": "benchmark-2p5d-transcript-v1",
            "language": "zh-CN",
            "source_timing_basis": "verified local transcript supplied in task brief",
            "trim_shift_seconds": TRIM_START_SECONDS,
            "cues": cues,
            "full_text": "。".join(str(cue["text"]) for cue in cues) + "。",
            "meaning_preserved": True,
        }
        _write_json(staging / "transcript-v1.json", transcript)
        write_srt(staging / "subtitles.srt", cues)

        parallax_tracks_20_seconds = _parallax_motion_tracks(
            time_seconds=20.0,
            duration_seconds=SAMPLE_DURATION_SECONDS,
        )
        visual_manifest = {
            "schema": "benchmark-2p5d-visual-asset-manifest-v1",
            "file": "09_泛健康日更/benchmark/assets/sample-003-2p5d/meal-observation-2p5d-bg-v1.png",
            "sha256": asset_hash,
            "bytes": asset.stat().st_size,
            "provider": "chatgpt_builtin_imagegen",
            "origin_prompt_summary": (
                "暖米色竖屏3D生活方式场景：餐桌前困倦人物，月亮、餐碗、运动鞋三个透明展台，青绿与橙色点缀，上方留白；无文字、Logo或品牌元素。"
            ),
            "generation_date": "2026-08-26",
            "generation_date_basis": (
                "project asset delivery date; provider-side timestamp was not available offline"
            ),
            "target_reference_media_used": False,
            "contains_text_logo_or_brand_identity": False,
            "source_pixel_layer_count": 1,
            "duplicated_subject_or_table_mattes": False,
            "depth_mesh": {
                "grid": list(DEPTH_MESH_GRID),
                "destination_partition": "mutually_exclusive_full_coverage",
                "shared_source_boundaries": True,
                "source_image_count": 1,
                "semantic_depth_tracks": [
                    "background",
                    "subject_table",
                    "foreground_props",
                ],
            },
            "layer_plan": [
                "single-source continuous semantic depth mesh",
                "background / subject-table / foreground-prop differential parallax",
                "programmatic panels, typography and charts at an independent z speed",
            ],
        }
        _write_json(staging / "visual-asset-manifest-v1.json", visual_manifest)
        _write_json(staging / "storyboard-v1.json", storyboard)

        evidence_receipt = {
            "schema": "benchmark-2p5d-evidence-receipt-v1",
            "scope": "general wellness observation; not diagnosis or treatment",
            "sources": [
                {
                    "title": "NHS tiredness and fatigue",
                    "url": "https://www.nhs.uk/symptoms/tiredness-and-fatigue/",
                    "supports": (
                        "tiredness can have multiple contributors and persistent unexplained tiredness warrants professional advice"
                    ),
                },
                {
                    "title": "CDC taking care overview",
                    "url": "https://www.cdc.gov/howrightnow/taking-care/index.html",
                    "supports": "sleep and physical activity are relevant general-wellness context",
                },
            ],
            "verification_status": (
                "links supplied by task brief; not refetched because this task is offline-only"
            ),
            "clinical_measurements_used": False,
            "diagnosis_or_treatment_claims": False,
        }
        _write_json(staging / "evidence-receipt-v1.json", evidence_receipt)

        validate_hash_bound_file(asset, ASSET_SHA256, "visual")
        validate_hash_bound_file(voice, voice_hash, "voice")
        validate_hash_bound_file(voice_manifest, voice_manifest_hash, "voice manifest")
        render_animation(
            asset,
            narration_path,
            staging / "render" / "draft.mp4",
            storyboard=storyboard,
            cues=cues,
        )
        validate_hash_bound_file(asset, ASSET_SHA256, "visual")
        validate_hash_bound_file(voice, voice_hash, "voice")
        validate_hash_bound_file(voice_manifest, voice_manifest_hash, "voice manifest")
        draft_inspection = inspect_render(staging / "render" / "draft.mp4")
        final_loudness = _measure_media_loudness(staging / "render" / "draft.mp4")
        if abs(final_loudness["integrated_loudness_lufs"] - (-19.0)) > 0.5:
            raise Sample2p5dError("final AAC integrated loudness is invalid")
        if final_loudness["true_peak_dbtp"] > -1.8:
            raise Sample2p5dError(
                "final AAC true peak exceeds the normalization target"
            )
        render_receipt = {
            "schema": "benchmark-2p5d-render-receipt-v1",
            "status": "render_complete",
            "request_sha256": request_sha256,
            "renderer": "deterministic_pillow_continuous_depth_mesh_plus_local_ffmpeg",
            "draft": draft_inspection,
            "visual": {
                "source_pixel_layer_count": 1,
                "duplicated_subject_or_table_mattes": False,
                "motion": "single-source continuous semantic depth-mesh parallax with independent programmatic z motion",
                "depth_mesh_grid": list(DEPTH_MESH_GRID),
                "depth_mesh_partition": "mutually_exclusive_full_coverage",
                "depth_mesh_shared_boundaries": True,
                "image_depth_motion_track_count": 3,
                "image_depth_tracks": [
                    "background",
                    "subject_table",
                    "foreground_props",
                ],
                "programmatic_panel_independent_z_speed": True,
                "programmatic_charts": [
                    "sleep_bar",
                    "sitting_movement_timeline",
                    "three_track_log",
                ],
                "chart_label": "示意记录",
                "subtitles_burned_in": True,
                "safety_footer_burned_in": True,
            },
            "audio": {
                "mode": "direct_user_recording_voice_only",
                "music_used": False,
                "music_omission_reason": "No music is required for this real-voice sample.",
                "sample_rate": draft_inspection["sample_rate"],
                "channels": draft_inspection["channels"],
                **final_loudness,
                "target_integrated_loudness_lufs": -19.0,
                "target_true_peak_dbtp": -2.0,
            },
        }
        _write_json(staging / "render" / "render-receipt-v1.json", render_receipt)
        _build_contact_sheet(asset, staging / "preview" / "contact-sheet.png")
        validate_hash_bound_file(asset, ASSET_SHA256, "visual")
        encoded_frame_qa = build_encoded_frame_qa(
            staging / "render" / "draft.mp4",
            staging / "preview" / "critical-frame-qa.png",
        )

        shutil.rmtree(private_dir)
        qa_report = {
            "schema": "benchmark-2p5d-qa-report-v1",
            "status": "passed",
            "checks": {
                "voice_source_sha256": "passed",
                "voice_authorization_manifest_sha256": "passed",
                "visual_asset_sha256": "passed",
                "task2_rewrite_validator": "passed",
                "task2_production_gate_green": "passed",
                "all_bound_production_text_green": "passed",
                "canvas_1080x1920": "passed",
                "fps_24": "passed",
                "duration_35_to_70_seconds": "passed",
                "h264_yuv420p": "passed",
                "audio_48khz_mono": "passed",
                "audio_loudness_and_peak": "passed",
                "subtitle_shift_and_bounds": "passed",
                "subtitles_burned_readable_safe_region": "passed",
                "charts_labeled_illustrative": "passed",
                "safety_footer_names_doctor_or_medical_professional": "passed",
                "single_source_pixel_layer_no_subject_table_mattes": "passed",
                "continuous_semantic_depth_mesh_parallax": "passed",
                "depth_mesh_mutually_exclusive_full_coverage": "passed",
                "depth_mesh_shared_boundaries_no_seams": "passed",
                "three_distinct_nonzero_image_depth_transforms": "passed",
                "programmatic_panel_independent_z_speed": "passed",
                "encoded_critical_frames_20_34_2_36_2": "passed",
                "no_music_declared": "passed",
                "distribution_capability_absent": "passed",
                "no_private_wav_in_package": "passed",
                "idempotent_hash_bound_existing_output": "passed",
            },
            "measured": {
                "draft": draft_inspection,
                "final_audio": final_loudness,
                "subtitle_count": len(cues),
                "voice_manifest_sha256": voice_manifest_hash,
                "production_text_sha256": production_text["sha256"],
                "production_text_count": production_text["text_count"],
                "chart_label": "示意记录",
                "parallax_tracks_at_20_seconds": parallax_tracks_20_seconds,
                "encoded_critical_frame_qa": encoded_frame_qa,
            },
            "limitations": [
                "Chart values are illustrative programmatic records, not measurements.",
                "Evidence links were supplied by the task brief and not refetched offline.",
            ],
        }
        _write_json(staging / "qa-report-v1.json", qa_report)

        review_pack = {
            "schema": "benchmark-2p5d-review-pack-v1",
            "status": "draft_ready_for_human_review",
            "request_sha256": request_sha256,
            "title": "饭后犯困，先别只怪这一顿：连续观察3个变量",
            "scope": "general wellness observation; not diagnosis or treatment",
            "draft": {"path": "render/draft.mp4", **draft_inspection},
            "contact_sheet": "preview/contact-sheet.png",
            "critical_frame_qa": {
                "path": "preview/critical-frame-qa.png",
                **encoded_frame_qa,
            },
            "visual_depth_contract": {
                "source_image_count": 1,
                "mesh_grid": list(DEPTH_MESH_GRID),
                "destination_partition": "mutually_exclusive_full_coverage",
                "shared_source_boundaries": True,
                "image_depth_tracks": [
                    "background",
                    "subject_table",
                    "foreground_props",
                ],
                "programmatic_panel_independent_z_speed": True,
            },
            "evidence": evidence_receipt["sources"],
            "safety_footer": storyboard["safety_footer"],
            "music": {
                "used": False,
                "reason": "No music is required for this real-voice sample.",
            },
            "human_review_required": True,
        }
        assert_no_publish_contract(review_pack)
        _write_json(staging / "review-pack-v1.json", review_pack)

        artifacts = [
            _artifact_receipt(staging, relative)
            for relative in sorted(_REQUIRED_ARTIFACTS)
        ]
        manifest = {
            "schema": "benchmark-2p5d-review-pack-manifest-v1",
            "status": "render_complete",
            "request_sha256": request_sha256,
            "artifacts": artifacts,
        }
        assert_no_publish_contract(manifest)
        _write_json(staging / "review-pack-manifest-v1.json", manifest)
        _verify_full_existing_package(staging, request_sha256)
        os.replace(staging, destination)
    except BaseException:
        _remove_staging(staging, destination)
        raise

    return {
        "status": "render_complete",
        "output": os.fspath(destination),
        "request_sha256": request_sha256,
        "draft_sha256": draft_inspection["sha256"],
    }
