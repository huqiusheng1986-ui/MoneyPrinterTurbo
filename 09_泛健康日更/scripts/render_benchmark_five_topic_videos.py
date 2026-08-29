#!/usr/bin/env python3
"""将已批准的五条本地配音渲染为原创2.5D竖屏审核稿。

本命令只写入本地审核制品，不包含发布、上传或账号凭据能力。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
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

from app.services.benchmark_2p5d_sample import (  # noqa: E402
    _measure_media_loudness,
    build_encoded_frame_qa,
    inspect_render,
    write_srt,
)
from app.services.benchmark_five_topic_production import (  # noqa: E402
    AI_DISCLOSURE,
    EXPECTED_CONTENT_IDS,
    FiveTopicProductionError,
    VIDEO_VERSION,
    approved_topic_inputs,
    build_storyboard,
    build_subtitle_cues,
    promote_validated_directory,
    render_programmatic_frame,
    safe_package_artifact,
    sha256_file,
    validate_production_batch,
)
from render_benchmark_five_topic_audio import (  # noqa: E402
    FiveTopicAudioError,
    validate_voice_pack,
)


REVIEW_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-006-five-topic-medical-review-v01"
)
PRODUCTION_ROOT = REVIEW_ROOT.parent / "batch-007-five-topic-production-v01"
FPS = 24
VIDEO_FILES = frozenset(
    {
        "AI-披露.txt",
        "preview-critical.png",
        "qa-receipt-v1.json",
        "render-receipt-v1.json",
        "script-v1.txt",
        "storyboard-v1.json",
        "subtitles.srt",
        "video.mp4",
    }
)


class FiveTopicVideoError(ValueError):
    """五题视频渲染或完整性验证失败。"""


_SRT_TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> "
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})$"
)


def _srt_seconds(groups: tuple[str, ...]) -> float:
    hours, minutes, seconds, milliseconds = (int(value) for value in groups)
    if minutes >= 60 or seconds >= 60:
        raise FiveTopicVideoError("SRT时间格式无效")
    return round(hours * 3600 + minutes * 60 + seconds + milliseconds / 1000, 3)


def parse_srt_cues(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeError) as exc:
        raise FiveTopicVideoError("SRT不是有效UTF-8文件") from exc
    blocks = text.strip().split("\n\n") if text.strip() else []
    if not blocks:
        raise FiveTopicVideoError("SRT没有字幕条目")
    cues: list[dict[str, Any]] = []
    previous_end = 0.0
    for expected_sequence, block in enumerate(blocks, start=1):
        lines = block.split("\n")
        if len(lines) != 3 or lines[0] != str(expected_sequence):
            raise FiveTopicVideoError("SRT序号或条目格式无效")
        match = _SRT_TIME_RE.fullmatch(lines[1])
        if match is None or not lines[2]:
            raise FiveTopicVideoError("SRT时间或文字无效")
        groups = match.groups()
        start = _srt_seconds(groups[:4])
        end = _srt_seconds(groups[4:])
        if start < previous_end or end <= start:
            raise FiveTopicVideoError("SRT时间不单调")
        cues.append(
            {
                "sequence": expected_sequence,
                "start_seconds": start,
                "end_seconds": end,
                "text": lines[2],
            }
        )
        previous_end = end
    return cues


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FiveTopicVideoError(f"{label}不是有效JSON") from exc
    if not isinstance(value, dict):
        raise FiveTopicVideoError(f"{label}根节点必须是对象")
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _video_root(content_id: str) -> Path:
    return PRODUCTION_ROOT / "topics" / content_id / VIDEO_VERSION


def _safe_status_update(content_id: str, state: str, next_action: str) -> None:
    path = PRODUCTION_ROOT / "batch-status-v1.json"
    status = _load_json(path, "生产批次状态")
    matches = [item for item in status.get("items", []) if item.get("content_id") == content_id]
    if len(matches) != 1:
        raise FiveTopicVideoError("生产状态没有唯一内容记录")
    matches[0]["state"] = state
    matches[0]["next_action"] = next_action
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        _write_json(temporary, status)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _render_mp4(
    *, storyboard: Mapping[str, Any], voice_path: Path, destination: Path
) -> None:
    duration = float(storyboard["duration_seconds"])
    frame_count = math.ceil(duration * FPS)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FiveTopicVideoError("FFmpeg不可用")
    log_path = destination.with_suffix(".ffmpeg.log")
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-nostdin",
        "-v",
        "warning",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s:v",
        "540x960",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-i",
        os.fspath(voice_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        "scale=1080:1920:flags=lanczos,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-t",
        f"{duration:.6f}",
        "-movflags",
        "+faststart",
        os.fspath(destination),
    ]
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
        try:
            if process.stdin is None:
                raise FiveTopicVideoError("无法打开渲染输入管道")
            for frame_index in range(frame_count):
                frame = render_programmatic_frame(
                    storyboard, time_seconds=min(duration, frame_index / FPS)
                )
                process.stdin.write(frame.tobytes())
            process.stdin.close()
            return_code = process.wait()
        except BaseException:
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            process.kill()
            process.wait()
            raise
    if return_code != 0:
        try:
            details = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            details = ""
        raise FiveTopicVideoError(f"FFmpeg渲染失败: {details.strip()}")
    log_path.unlink(missing_ok=True)


def validate_video_pack(
    content_id: str, *, root_override: Path | None = None
) -> dict[str, Any]:
    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    voice = validate_voice_pack(content_id)
    root = _video_root(content_id) if root_override is None else Path(root_override)
    if (
        not root.is_dir()
        or root.is_symlink()
        or {item.name for item in root.iterdir()} != VIDEO_FILES
    ):
        raise FiveTopicVideoError(f"{content_id}视频包文件不完整")
    files = {
        filename: safe_package_artifact(root, filename) for filename in VIDEO_FILES
    }
    render_receipt = _load_json(files["render-receipt-v1.json"], "视频渲染回执")
    qa = _load_json(files["qa-receipt-v1.json"], "视频质检回执")
    voice_receipt_path = safe_package_artifact(
        PRODUCTION_ROOT / "topics" / content_id / "voice-v01",
        "voice-receipt-v1.json",
    )
    if (
        render_receipt.get("schema") != "benchmark-five-topic-2p5d-render-v3"
        or render_receipt.get("status") != "draft_render_complete"
        or render_receipt.get("content_id") != content_id
        or render_receipt.get("script_sha256") != approved["script_sha256"]
        or render_receipt.get("approval_receipt_sha256")
        != approved["approval_receipt_sha256"]
        or render_receipt.get("voice_sha256") != voice["audio"]["wav_sha256"]
        or render_receipt.get("voice_receipt_sha256")
        != sha256_file(voice_receipt_path)
        or render_receipt.get("video_sha256") != sha256_file(files["video.mp4"])
        or render_receipt.get("storyboard_sha256")
        != sha256_file(files["storyboard-v1.json"])
        or render_receipt.get("subtitle_sha256") != sha256_file(files["subtitles.srt"])
        or render_receipt.get("target_account_media_used") is not False
        or render_receipt.get("target_account_voice_copied_or_cloned") is not False
        or render_receipt.get("distribution_capability_absent") is not True
    ):
        raise FiveTopicVideoError(f"{content_id}视频渲染回执绑定无效")
    if files["script-v1.txt"].read_text(encoding="utf-8") != approved["script"] + "\n":
        raise FiveTopicVideoError(f"{content_id}视频稿与批准稿不一致")
    if files["AI-披露.txt"].read_text(encoding="utf-8") != AI_DISCLOSURE + "\n":
        raise FiveTopicVideoError(f"{content_id}视频 AI披露不一致")
    expected_duration = float(voice["audio"]["wav_media"]["duration_seconds"])
    canonical_cues = build_subtitle_cues(
        approved["script"], duration_seconds=expected_duration
    )
    canonical_storyboard = build_storyboard(
        content_id=content_id,
        outline=approved["outline"],
        duration_seconds=expected_duration,
        cues=canonical_cues,
    )
    storyboard = _load_json(files["storyboard-v1.json"], "视频分镜")
    if storyboard != canonical_storyboard:
        raise FiveTopicVideoError(f"{content_id}分镜不是批准稿生成的规范版本")
    expected_srt_cues = [
        {
            "sequence": cue.get("sequence"),
            "start_seconds": cue.get("start_seconds"),
            "end_seconds": cue.get("end_seconds"),
            "text": cue.get("text"),
        }
        for cue in canonical_cues
    ]
    if parse_srt_cues(files["subtitles.srt"]) != expected_srt_cues:
        raise FiveTopicVideoError(f"{content_id}实际SRT不是批准稿生成的规范版本")
    media = inspect_render(files["video.mp4"], expected_duration=expected_duration)
    loudness = _measure_media_loudness(files["video.mp4"])
    if (
        qa.get("schema") != "benchmark-five-topic-automatic-qa-v3"
        or qa.get("status") != "automatic_qa_passed"
        or qa.get("content_id") != content_id
        or qa.get("media") != media
        or qa.get("loudness") != loudness
        or qa.get("preview_sha256") != sha256_file(files["preview-critical.png"])
        or qa.get("medical_review") != {"status": "approved", "reviewer": "胡秋生"}
        or qa.get("independent_human_final_review") != "pending"
        or qa.get("publish_ready") is not False
        or qa.get("distribution_capability_absent") is not True
    ):
        raise FiveTopicVideoError(f"{content_id}视频自动质检回执无效")
    return qa


def _render_one(content_id: str) -> dict[str, Any]:
    approved = approved_topic_inputs(
        review_root=REVIEW_ROOT,
        output_root=PRODUCTION_ROOT,
        content_id=content_id,
    )
    voice = validate_voice_pack(content_id)
    destination = _video_root(content_id)
    if destination.exists():
        return validate_video_pack(content_id)
    topic_root = destination.parent
    staging = topic_root / f".{VIDEO_VERSION}.staging-{uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        duration = float(voice["audio"]["wav_media"]["duration_seconds"])
        cues = build_subtitle_cues(approved["script"], duration_seconds=duration)
        storyboard = build_storyboard(
            content_id=content_id,
            outline=approved["outline"],
            duration_seconds=duration,
            cues=cues,
        )
        storyboard_path = staging / "storyboard-v1.json"
        subtitle_path = staging / "subtitles.srt"
        video_path = staging / "video.mp4"
        preview_path = staging / "preview-critical.png"
        _write_json(storyboard_path, storyboard)
        write_srt(subtitle_path, cues)
        (staging / "script-v1.txt").write_text(
            approved["script"] + "\n", encoding="utf-8", newline="\n"
        )
        (staging / "AI-披露.txt").write_text(
            AI_DISCLOSURE + "\n", encoding="utf-8", newline="\n"
        )
        _render_mp4(
            storyboard=storyboard,
            voice_path=safe_package_artifact(topic_root / "voice-v01", "voice.wav"),
            destination=video_path,
        )
        media = inspect_render(video_path, expected_duration=duration)
        loudness = _measure_media_loudness(video_path)
        timestamps = tuple(round(duration * ratio, 3) for ratio in (0.18, 0.5, 0.82))
        preview = build_encoded_frame_qa(
            video_path,
            preview_path,
            timestamps=timestamps,
        )
        render_receipt = {
            "schema": "benchmark-five-topic-2p5d-render-v3",
            "status": "draft_render_complete",
            "content_id": content_id,
            "topic": approved["topic"],
            "script_sha256": approved["script_sha256"],
            "approval_receipt_sha256": approved["approval_receipt_sha256"],
            "voice_sha256": voice["audio"]["wav_sha256"],
            "voice_receipt_sha256": sha256_file(
                safe_package_artifact(topic_root / "voice-v01", "voice-receipt-v1.json")
            ),
            "storyboard_sha256": sha256_file(storyboard_path),
            "subtitle_sha256": sha256_file(subtitle_path),
            "video_sha256": sha256_file(video_path),
            "video_bytes": video_path.stat().st_size,
            "renderer": "deterministic_pillow_programmatic_2p5d_plus_local_ffmpeg",
            "canvas": [1080, 1920],
            "fps": FPS,
            "audio_mix": "voice_only_no_music_review_draft",
            "music_used": False,
            "no_music_fallback_available": True,
            "caption_timing_method": "approved-script character-weighted draft alignment",
            "target_account_media_used": False,
            "target_account_voice_copied_or_cloned": False,
            "reference_audio_used": False,
            "distribution_capability_absent": True,
        }
        qa = {
            "schema": "benchmark-five-topic-automatic-qa-v3",
            "status": "automatic_qa_passed",
            "content_id": content_id,
            "media": media,
            "loudness": loudness,
            "preview": preview,
            "preview_sha256": sha256_file(preview_path),
            "subtitle_full_script_coverage": True,
            "subtitle_line_max_characters": 18,
            "chart_values_are_non_medical_illustrations": True,
            "medical_review": {"status": "approved", "reviewer": "胡秋生"},
            "independent_human_final_review": "pending",
            "publish_ready": False,
            "distribution_capability_absent": True,
        }
        _write_json(staging / "render-receipt-v1.json", render_receipt)
        _write_json(staging / "qa-receipt-v1.json", qa)
        verified = promote_validated_directory(
            staging=staging,
            destination=destination,
            validate_staging=lambda candidate: validate_video_pack(
                content_id, root_override=candidate
            ),
            after_promote=lambda: _safe_status_update(
                content_id, "automatic_qa_complete", "independent_human_review"
            ),
        )
        return verified
    except BaseException:
        if (
            staging.exists()
            and staging.parent == topic_root
            and staging.name.startswith(f".{VIDEO_VERSION}.staging-")
        ):
            shutil.rmtree(staging)
        raise


def render_available_videos(*, verify_only: bool = False) -> dict[str, Any]:
    validate_production_batch(review_root=REVIEW_ROOT, output_root=PRODUCTION_ROOT)
    completed: list[dict[str, Any]] = []
    waiting: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    for content_id in EXPECTED_CONTENT_IDS:
        try:
            if _video_root(content_id).exists():
                qa = validate_video_pack(content_id)
            elif not (PRODUCTION_ROOT / "topics" / content_id / "voice-v01").exists():
                waiting.append({"content_id": content_id, "reason": "voice_pending"})
                continue
            elif verify_only:
                waiting.append({"content_id": content_id, "reason": "video_pending"})
                continue
            else:
                qa = _render_one(content_id)
            completed.append(
                {
                    "content_id": content_id,
                    "duration_seconds": qa["media"]["duration_seconds"],
                    "video_sha256": qa["media"]["sha256"],
                }
            )
        except (
            FiveTopicAudioError,
            FiveTopicProductionError,
            FiveTopicVideoError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            failures.append({"content_id": content_id, "error": str(exc)})
            if not verify_only:
                _safe_status_update(content_id, "video_failed", "retry_local_video")
    status = (
        "video_batch_complete"
        if len(completed) == len(EXPECTED_CONTENT_IDS) and not failures
        else "video_batch_in_progress"
    )
    return {
        "status": status,
        "batch_id": "HB20260829",
        "completed": completed,
        "waiting": waiting,
        "failures": failures,
        "publish_ready": False,
        "distribution_capability_absent": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = render_available_videos(verify_only=args.verify_only)
    except (
        FiveTopicAudioError,
        FiveTopicProductionError,
        FiveTopicVideoError,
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
