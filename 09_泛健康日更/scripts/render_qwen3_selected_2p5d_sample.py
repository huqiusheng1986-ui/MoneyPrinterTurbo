"""Render the human-selected Qwen3 full-script voice into an isolated 2.5D sample."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Mapping, Sequence
import unicodedata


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
    _measure_media_loudness,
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
    FULLSCRIPT_TEXT,
    Qwen3Round3Error,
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
    return retime_storyboard(
        build_storyboard(),
        _timeline_cues(cues),
        duration_seconds=SELECTED_DURATION_SECONDS,
        phase_end_cue_indexes=(1, 4, 5, 7, 12),
    )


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


def _expected_transcript(cues: Sequence[Mapping[str, object]]) -> dict[str, object]:
    return {
        "schema": "benchmark-qwen3-selected-transcript-v1",
        "language": "zh-CN",
        "selected_blind_label": "试听-02",
        "script": FULLSCRIPT_TEXT,
        "script_sha256": hashlib.sha256(FULLSCRIPT_TEXT.encode("utf-8")).hexdigest(),
        "alignment": {
            "method": "offline faster-whisper word timestamps grouped into safe subtitle lines",
            "model": "Systran/faster-whisper-small",
            "machine_check_only": True,
        },
        "medical_escalation_spoken": True,
        "cues": list(cues),
    }


def _artifact(root: Path, relative: str) -> dict[str, object]:
    path = root / relative
    if path.is_symlink() or not path.is_file():
        raise SelectedSampleError(f"missing selected sample artifact: {relative}")
    return {"path": relative, "sha256": sha256_file(path), "bytes": path.stat().st_size}


def _validate_selected_sample_contents(output: Path) -> dict[str, object]:
    if output.is_symlink() or not output.is_dir():
        raise SelectedSampleError("selected sample directory is missing or unsafe")
    reject_reparse_points(output, "selected sample")
    if {item.name for item in output.iterdir()} != ALLOWED_FILES:
        raise SelectedSampleError("selected sample file set is invalid")
    if {item.name for item in (output / "preview").iterdir()} != {
        "critical-frame-qa.png"
    }:
        raise SelectedSampleError("selected sample preview file set is invalid")
    if {item.name for item in (output / "render").iterdir()} != {"draft.mp4"}:
        raise SelectedSampleError("selected sample render file set is invalid")

    source = validate_selected_source(DEFAULT_VOICE_PACK)
    cues = build_selected_cues()
    storyboard = build_selected_storyboard(cues)
    gate = validate_green_concept(
        CATALOG_PATH,
        default_rewrite_payload(),
        storyboard=storyboard,
        cues=cues,
    )
    if _load_json(output / "storyboard-v1.json") != storyboard:
        raise SelectedSampleError("selected storyboard changed")
    if _load_json(output / "transcript-v1.json") != _expected_transcript(cues):
        raise SelectedSampleError("selected transcript changed")
    if (output / "subtitles.srt").read_text(encoding="utf-8") != build_srt(cues):
        raise SelectedSampleError("selected subtitles changed")
    if _load_json(output / "medical-review-v1.json") != _expected_medical_review(
        gate, cues
    ):
        raise SelectedSampleError("medical approval receipt changed")
    if _load_json(output / "evidence-receipt-v1.json") != build_evidence_receipt():
        raise SelectedSampleError("medical evidence receipt changed")
    if (output / "AI-披露.txt").read_text(encoding="utf-8").strip() != AI_DISCLOSURE:
        raise SelectedSampleError("AI disclosure changed")

    draft = output / "render" / "draft.mp4"
    render = inspect_render(draft, expected_duration=SELECTED_DURATION_SECONDS)
    loudness = _measure_media_loudness(draft)
    if abs(loudness["integrated_loudness_lufs"] - (-19.0)) > 0.5:
        raise SelectedSampleError("selected sample loudness is outside review limits")
    if loudness["true_peak_dbtp"] > -1.5:
        raise SelectedSampleError("selected sample true peak is outside review limits")
    preview = output / "preview" / "critical-frame-qa.png"
    preview_receipt = _artifact(output, "preview/critical-frame-qa.png")
    receipt = _load_json(output / "selected-voice-render-receipt-v1.json")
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
        },
        "visual": {
            "asset_sha256": ASSET_SHA256,
            "original_project_visual_reused": True,
            "target_account_media_used": False,
            "canvas": [1080, 1920],
            "fps": 24,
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
            )
        ],
    }
    if receipt != expected_receipt:
        raise SelectedSampleError("selected sample review receipt changed")
    assert_no_publish_contract(receipt)
    if not preview.is_file():
        raise SelectedSampleError("selected sample preview is missing")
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
    _write_json(output / "storyboard-v1.json", storyboard)
    _write_json(output / "transcript-v1.json", _expected_transcript(cues))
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
        },
        "visual": {
            "asset_sha256": ASSET_SHA256,
            "original_project_visual_reused": True,
            "target_account_media_used": False,
            "canvas": [1080, 1920],
            "fps": 24,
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
