from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from pydub import AudioSegment


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_2p5d_sample import (  # noqa: E402
    _measure_media_loudness,
    assert_no_publish_contract,
    build_storyboard,
    default_rewrite_payload,
    inspect_render,
    normalize_narration,
    render_animation,
    sha256_file,
    validate_green_concept,
)
from app.services.benchmark_neural_voice_audition import (  # noqa: E402
    NeuralVoiceAuditionError,
    RenderedSection,
    build_conversational_delivery_sections,
    build_delivery_sections,
    build_delivery_text,
    compose_timeline,
    parse_edge_srt,
    retime_storyboard,
    write_timeline_srt,
)


VOICE_NAME = "zh-CN-XiaoxiaoNeural"
LEADING_SILENCE_SECONDS = 0.45
CATALOG_PATH = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)


def _write_json(path: Path, payload: object) -> None:
    assert_no_publish_contract(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _run_edge_tts(
    *,
    text: str,
    voice_name: str,
    rate_percent: int,
    pitch_hz: int,
    media_path: Path,
    subtitle_path: Path,
) -> None:
    command = [
        sys.executable,
        "-m",
        "edge_tts",
        "--voice",
        voice_name,
        f"--rate={rate_percent:+d}%",
        f"--pitch={pitch_hz:+d}Hz",
        "--text",
        text,
        "--write-media",
        os.fspath(media_path),
        "--write-subtitles",
        os.fspath(subtitle_path),
    ]
    last_error = "unknown synthesis failure"
    for _attempt in range(3):
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        if (
            completed.returncode == 0
            and media_path.is_file()
            and media_path.stat().st_size > 0
            and subtitle_path.is_file()
            and subtitle_path.stat().st_size > 0
        ):
            return
        last_error = (completed.stderr or completed.stdout or last_error).strip()
    raise NeuralVoiceAuditionError(f"neural voice synthesis failed: {last_error}")


def _build_request_sha256(
    *,
    transcript_sha256: str,
    asset_sha256: str,
    voice_name: str,
    delivery_mode: str,
    delivery_text_sha256: str,
) -> str:
    payload = {
        "schema": "benchmark-neural-voice-audition-request-v1",
        "transcript_sha256": transcript_sha256,
        "asset_sha256": asset_sha256,
        "voice_name": voice_name,
        "delivery_mode": delivery_mode,
        "delivery_text_sha256": delivery_text_sha256,
        "leading_silence_seconds": LEADING_SILENCE_SECONDS,
        "delivery_engine": "semantic_sections_dynamic_rate_and_pitch",
        "subtitle_alignment": "provider_sentence_boundaries_then_approved_text_binding",
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_audition(
    *,
    source_dir: Path,
    asset_path: Path,
    output_dir: Path,
    voice_name: str,
    delivery_mode: str = "approved",
) -> dict[str, object]:
    if output_dir.exists():
        raise NeuralVoiceAuditionError("output directory already exists")
    transcript_path = source_dir / "transcript-v1.json"
    if not transcript_path.is_file() or not asset_path.is_file():
        raise NeuralVoiceAuditionError("source transcript or visual asset is missing")
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    approved_cues = transcript.get("cues")
    if not isinstance(approved_cues, list):
        raise NeuralVoiceAuditionError("source transcript cues are invalid")
    storyboard = build_storyboard()
    if delivery_mode == "approved":
        sections = build_delivery_sections(approved_cues, storyboard)
        phase_end_cue_indexes = (0, 2, 3, 5, 8)
    elif delivery_mode == "conversational":
        sections = build_conversational_delivery_sections(storyboard)
        phase_end_cue_indexes = (1, 4, 7, 10, 12)
    else:
        raise NeuralVoiceAuditionError("delivery mode is invalid")
    transcript_sha256 = sha256_file(transcript_path)
    asset_sha256 = sha256_file(asset_path)
    delivery_text_sha256 = hashlib.sha256(
        "".join(str(cue["text"]) for section in sections for cue in section.cues).encode(
            "utf-8"
        )
    ).hexdigest()
    request_sha256 = _build_request_sha256(
        transcript_sha256=transcript_sha256,
        asset_sha256=asset_sha256,
        voice_name=voice_name,
        delivery_mode=delivery_mode,
        delivery_text_sha256=delivery_text_sha256,
    )

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = output_dir.parent / f".{output_dir.name}.staging"
    if staging.exists():
        raise NeuralVoiceAuditionError("verified staging directory already exists")
    staging.mkdir()
    try:
        with TemporaryDirectory(prefix="mpt-neural-voice-") as temporary:
            temporary_root = Path(temporary)
            rendered_sections: list[RenderedSection] = []
            section_audio: list[AudioSegment] = []
            section_receipts: list[dict[str, object]] = []
            for index, section in enumerate(sections, start=1):
                media_path = temporary_root / f"section-{index:02d}.mp3"
                subtitle_path = temporary_root / f"section-{index:02d}.srt"
                delivery_text = build_delivery_text(section)
                _run_edge_tts(
                    text=delivery_text,
                    voice_name=voice_name,
                    rate_percent=section.rate_percent,
                    pitch_hz=section.pitch_hz,
                    media_path=media_path,
                    subtitle_path=subtitle_path,
                )
                audio = AudioSegment.from_file(media_path).set_frame_rate(48000).set_channels(1)
                duration_seconds = len(audio) / 1000
                local_cues = parse_edge_srt(
                    subtitle_path.read_text(encoding="utf-8"),
                    tuple(str(cue["text"]) for cue in section.cues),
                )
                if local_cues[-1].end_seconds > duration_seconds + 0.12:
                    raise NeuralVoiceAuditionError("subtitle extends past synthesized audio")
                rendered_sections.append(
                    RenderedSection(
                        section_id=section.section_id,
                        duration_seconds=duration_seconds,
                        pause_after_seconds=section.pause_after_seconds,
                        cues=local_cues,
                    )
                )
                section_audio.append(audio)
                section_receipts.append(
                    {
                        "section_id": section.section_id,
                        "rate_percent": section.rate_percent,
                        "pitch_hz": section.pitch_hz,
                        "pause_after_seconds": section.pause_after_seconds,
                        "duration_seconds": duration_seconds,
                        "approved_cue_sequences": [cue["sequence"] for cue in section.cues],
                        "approved_text_sha256": hashlib.sha256(
                            "".join(str(cue["text"]) for cue in section.cues).encode("utf-8")
                        ).hexdigest(),
                    }
                )

            timeline = compose_timeline(
                rendered_sections,
                leading_silence_seconds=LEADING_SILENCE_SECONDS,
            )
            if not 35 <= timeline.duration_seconds <= 70:
                raise NeuralVoiceAuditionError("natural narration duration is outside 35-70 seconds")
            combined = AudioSegment.silent(
                duration=round(LEADING_SILENCE_SECONDS * 1000), frame_rate=48000
            ).set_channels(1)
            for section, audio in zip(sections, section_audio):
                combined += audio
                combined += AudioSegment.silent(
                    duration=round(section.pause_after_seconds * 1000), frame_rate=48000
                ).set_channels(1)
            raw_narration = temporary_root / "narration-assembled.wav"
            combined.export(raw_narration, format="wav", parameters=["-acodec", "pcm_s16le"])
            normalized_narration = temporary_root / "narration-normalized.wav"
            normalization = normalize_narration(
                raw_narration,
                normalized_narration,
                trim_start=0.0,
                trim_end=timeline.duration_seconds,
            )

            retimed_storyboard = retime_storyboard(
                storyboard,
                timeline.cues,
                duration_seconds=timeline.duration_seconds,
                phase_end_cue_indexes=phase_end_cue_indexes,
            )
            render_cues = [
                {
                    "sequence": index,
                    "text": cue.text,
                    "start_seconds": cue.start_seconds,
                    "end_seconds": cue.end_seconds,
                }
                for index, cue in enumerate(timeline.cues, start=1)
            ]
            gate_receipt = validate_green_concept(
                CATALOG_PATH,
                default_rewrite_payload(),
                storyboard=retimed_storyboard,
                cues=render_cues,
            )
            write_timeline_srt(
                staging / "subtitles.srt",
                timeline.cues,
                duration_seconds=timeline.duration_seconds,
            )
            _write_json(staging / "storyboard-v1.json", retimed_storyboard)
            _write_json(
                staging / "transcript-v1.json",
                {
                    "schema": "benchmark-neural-voice-transcript-v1",
                    "language": "zh-CN",
                    "source_transcript": "../sample-003-2p5d/transcript-v1.json",
                    "source_transcript_sha256": transcript_sha256,
                    "delivery_mode": delivery_mode,
                    "source_words_rewritten": delivery_mode == "conversational",
                    "meaning_preserved": True,
                    "punctuation_used_as_delivery_direction": True,
                    "medical_escalation_spoken": True,
                    "cues": render_cues,
                },
            )
            render_animation(
                asset_path,
                normalized_narration,
                staging / "render" / "draft.mp4",
                duration_seconds=timeline.duration_seconds,
                storyboard=retimed_storyboard,
                cues=render_cues,
            )

        inspection = inspect_render(
            staging / "render" / "draft.mp4",
            expected_duration=timeline.duration_seconds,
        )
        loudness = _measure_media_loudness(staging / "render" / "draft.mp4")
        if abs(loudness["integrated_loudness_lufs"] - (-19.0)) > 0.5:
            raise NeuralVoiceAuditionError("final integrated loudness is invalid")
        if loudness["true_peak_dbtp"] > -1.8:
            raise NeuralVoiceAuditionError("final true peak exceeds target")
        receipt = {
            "schema": "benchmark-2p5d-neural-voice-audition-v1",
            "status": "ready_for_human_listening_review",
            "request_sha256": request_sha256,
            "voice": {
                "provider": "Microsoft Edge neural speech",
                "name": voice_name,
                "synthetic_voice": True,
                "disclosure_required": "本视频使用人工智能合成配音。",
                "network_transfer": "approved narration text only",
                "target_account_voice_copied_or_cloned": False,
            },
            "delivery": {
                "mode": delivery_mode,
                "method": "semantic sections with dynamic native synthesis",
                "audio_time_stretching_used": False,
                "subtitle_timing": "generated from real speech boundaries",
                "leading_silence_seconds": LEADING_SILENCE_SECONDS,
                "sections": section_receipts,
            },
            "medical_gate": {
                "classification": gate_receipt["classification"],
                "production_allowed": gate_receipt["production_allowed"],
                "production_text_sha256": gate_receipt["production_text_sha256"],
                "reviewer": "胡秋生",
                "source_words_rewritten": delivery_mode == "conversational",
                "meaning_preserved": True,
                "medical_escalation_is_spoken": True,
            },
            "visual": {
                "asset_sha256": asset_sha256,
                "target_account_media_used": False,
                "original_project_visual_reused": True,
            },
            "render": {
                "path": "render/draft.mp4",
                **inspection,
                **loudness,
            },
            "normalization": normalization,
            "original_user_voice_sample_modified": False,
            "distribution_capability_absent": True,
        }
        _write_json(staging / "neural-voice-audition-receipt-v1.json", receipt)
        staging.rename(output_dir)
        return receipt
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成按语义变速的中文神经配音2.5D审核样片")
    parser.add_argument("--source", required=True)
    parser.add_argument("--asset", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--voice", default=VOICE_NAME)
    parser.add_argument(
        "--delivery", choices=("approved", "conversational"), default="approved"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        receipt = build_audition(
            source_dir=Path(args.source),
            asset_path=Path(args.asset),
            output_dir=Path(args.output),
            voice_name=args.voice,
            delivery_mode=args.delivery,
        )
    except (NeuralVoiceAuditionError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
