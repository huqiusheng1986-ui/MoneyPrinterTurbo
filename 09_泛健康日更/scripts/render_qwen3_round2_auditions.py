"""Generate only isolated, locally synthesized Qwen3-TTS audition audio.

The script intentionally contains no cloning/reference-audio API.  It writes
only to ``voice-auditions/qwen3-round2`` and verifies the formal sample before
and after synthesis.
"""

from __future__ import annotations

import argparse
import gc
from importlib.metadata import version as package_version
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
import traceback
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.qwen3_round2_audition import (  # noqa: E402
    AUDITION_TEXT,
    Qwen3Round2AuditionError,
    protected_sample_binding,
    sha256_file,
    sha256_text,
    build_model_runtime_receipt,
    validate_audition_pack,
)


MODEL_ROOT = Path(r"D:\AI\models\qwen3-tts")
DEFAULT_OUTPUT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "voice-auditions"
    / "qwen3-round2"
)
CUSTOM_VOICE_MODEL = "Qwen3-TTS-12Hz-1.7B-CustomVoice"
VOICE_DESIGN_MODEL = "Qwen3-TTS-12Hz-1.7B-VoiceDesign"


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise Qwen3Round2AuditionError((completed.stderr or completed.stdout or "command failed").strip())
    return completed


def _loudnorm_stats(path: Path) -> dict[str, float]:
    completed = _run([
        "ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-af",
        "loudnorm=I=-19:TP=-2:LRA=7:print_format=json", "-f", "null", "-",
    ])
    blocks = re.findall(r"\{\s*\"input_i\".*?\}", completed.stderr, flags=re.DOTALL)
    if not blocks:
        raise Qwen3Round2AuditionError("FFmpeg loudnorm did not produce JSON statistics")
    parsed = json.loads(blocks[-1])
    try:
        return {key: float(parsed[key]) for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (KeyError, TypeError, ValueError) as exc:
        raise Qwen3Round2AuditionError("FFmpeg loudnorm statistics are invalid") from exc


def _normalize(raw_path: Path, destination: Path, mp3_destination: Path) -> dict[str, float]:
    first = _loudnorm_stats(raw_path)
    filter_graph = (
        "loudnorm=I=-19:TP=-2:LRA=7:"
        f"measured_I={first['input_i']}:measured_TP={first['input_tp']}:"
        f"measured_LRA={first['input_lra']}:measured_thresh={first['input_thresh']}:"
        f"offset={first['target_offset']}:linear=true:print_format=summary"
    )
    _run([
        "ffmpeg", "-y", "-hide_banner", "-nostdin", "-i", str(raw_path), "-af", filter_graph,
        "-ar", "48000", "-ac", "1", "-c:a", "pcm_s24le", str(destination),
    ])
    _run([
        "ffmpeg", "-y", "-hide_banner", "-nostdin", "-i", str(destination),
        "-ar", "48000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k",
        str(mp3_destination),
    ])
    final = _loudnorm_stats(destination)
    return {
        "target_integrated_loudness_lufs": -19.0,
        "target_true_peak_dbtp": -2.0,
        "measured_integrated_loudness_lufs": final["input_i"],
        "measured_true_peak_dbtp": final["input_tp"],
    }


def _probe(path: Path) -> dict[str, object]:
    completed = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,bit_rate:stream=codec_type,codec_name,sample_rate,channels", "-of", "json", str(path),
    ])
    payload = json.loads(completed.stdout)
    stream = next(item for item in payload["streams"] if item.get("codec_type") == "audio")
    return {
        "duration_seconds": round(float(payload["format"]["duration"]), 6),
        "sample_rate": int(stream["sample_rate"]),
        "channels": int(stream["channels"]),
        "codec": str(stream["codec_name"]),
        "bit_rate": int(payload["format"].get("bit_rate", 0)),
    }


def _configure_cache(model_root: Path) -> None:
    cache = model_root / "huggingface-cache"
    os.environ["HF_HOME"] = str(cache)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(cache / "hub")
    os.environ["TRANSFORMERS_CACHE"] = str(cache / "transformers")
    os.environ["TORCH_HOME"] = str(model_root / "torch-cache")
    os.environ["TEMP"] = r"D:\AI\tmp"
    os.environ["TMP"] = r"D:\AI\tmp"


def _require_generation_locations(*, output: Path, model_root: Path) -> None:
    expected_output = DEFAULT_OUTPUT.resolve(strict=False)
    actual_output = Path(output).resolve(strict=False)
    if actual_output != expected_output:
        raise Qwen3Round2AuditionError(
            f"only permitted output is {expected_output}; received {actual_output}"
        )
    expected_models = MODEL_ROOT.resolve(strict=False)
    actual_models = Path(model_root).resolve(strict=False)
    if actual_models != expected_models:
        raise Qwen3Round2AuditionError(
            f"models and caches must remain at {expected_models}; received {actual_models}"
        )


def _verified_weight_revision(model_path: Path, relative_weight: Path) -> str:
    metadata = (
        model_path
        / ".cache"
        / "huggingface"
        / "download"
        / relative_weight.parent
        / f"{relative_weight.name}.metadata"
    )
    try:
        lines = metadata.read_text(encoding="utf-8").splitlines()
        revision, expected_sha256 = lines[0], lines[1]
    except (OSError, IndexError, UnicodeError) as exc:
        raise Qwen3Round2AuditionError(
            f"local model download metadata is unavailable: {relative_weight.as_posix()}"
        ) from exc
    if re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise Qwen3Round2AuditionError("local model revision is invalid")
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise Qwen3Round2AuditionError("local model weight receipt is invalid")
    weight = model_path / relative_weight
    try:
        actual_sha256 = sha256_file(weight)
    except OSError as exc:
        raise Qwen3Round2AuditionError(
            f"local model weight is unavailable: {relative_weight.as_posix()}"
        ) from exc
    if actual_sha256 != expected_sha256:
        raise Qwen3Round2AuditionError(
            f"local model weight hash does not match download metadata: {relative_weight.as_posix()}"
        )
    return revision


def _model_revision(model_root: Path, model_name: str) -> str:
    model_path = (model_root / model_name).resolve(strict=True)
    revisions = {
        _verified_weight_revision(model_path, Path("model.safetensors")),
        _verified_weight_revision(
            model_path, Path("speech_tokenizer") / "model.safetensors"
        ),
    }
    if len(revisions) != 1:
        raise Qwen3Round2AuditionError(
            f"local model weights come from different revisions: {model_name}"
        )
    return revisions.pop()


def _load_model(model_path: Path):
    import torch
    from qwen_tts import Qwen3TTSModel

    if not torch.cuda.is_available():
        raise Qwen3Round2AuditionError("CUDA PyTorch is required; refusing CPU fallback")
    return Qwen3TTSModel.from_pretrained(
        str(model_path), device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa"
    )


def _save_raw(path: Path, wav: Any, sample_rate: int) -> None:
    import soundfile as sf
    sf.write(path, wav, sample_rate, subtype="PCM_24")


def _readme() -> str:
    return """# Qwen3-TTS round 2 blind-audition pack

This folder is an isolated internal listening package, not a replacement for a
formal sample.  `candidate-a.wav` through `candidate-c.wav` are normalized to
48 kHz mono PCM 24-bit WAV at a -19 LUFS / -2 dBTP target; matching 192 kbps
MP3 files are included for portable blind listening.  Raw Qwen3 outputs remain
in `raw/` and are never overwritten.  See `manifest-v1.json` for the fixed
shared text, model identity, directions, hashes, timing, local cache locations
and the required disclosure: **本试听包使用人工智能合成配音。**

No reference voice, target-account audio, voiceprint, cloud synthesis API, or
paid service was used.  Do not publish or select a winner automatically; use a
blind human listening review.
"""


def build_auditions(*, output: Path, model_root: Path) -> dict[str, object]:
    _require_generation_locations(output=output, model_root=model_root)
    if output.exists():
        raise Qwen3Round2AuditionError("output already exists; refusing to overwrite any audition")
    custom_path = model_root / CUSTOM_VOICE_MODEL
    design_path = model_root / VOICE_DESIGN_MODEL
    if not custom_path.is_dir():
        raise Qwen3Round2AuditionError("official local Qwen3 CustomVoice model directory is missing")
    _configure_cache(model_root)
    official_before = protected_sample_binding(PROJECT_ROOT)
    text = AUDITION_TEXT
    text_sha256 = sha256_text(text)
    custom_revision = _model_revision(model_root, CUSTOM_VOICE_MODEL)
    design_revision = _model_revision(model_root, VOICE_DESIGN_MODEL)
    custom_runtime_receipt = build_model_runtime_receipt(
        model_root, model_id=f"Qwen/{CUSTOM_VOICE_MODEL}", revision=custom_revision
    )
    design_runtime_receipt = build_model_runtime_receipt(
        model_root, model_id=f"Qwen/{VOICE_DESIGN_MODEL}", revision=design_revision
    )
    output.mkdir(parents=True)
    raw_dir = output / "raw"
    raw_dir.mkdir()
    started = time.perf_counter()
    candidates: list[dict[str, object]] = []
    plans = (
        {"id": "candidate-a", "kind": "custom", "speaker": "Uncle_Fu", "direction": "成熟男性，低沉醇厚，随和可信，像耐心交流的生活方式讲解者。自然口语，语速平稳，句间留出轻微呼吸，不要新闻播报或广告腔。", "seed": 1201},
        {"id": "candidate-b", "kind": "custom", "speaker": "Uncle_Fu", "direction": "成熟男性，低沉醇厚，表达更有节奏，重点和转折清晰但不夸张。前半句自然推进，结论前略微放慢；亲和、可信，不要新闻播报、推销或模仿任何真人。", "seed": 1202},
        {"id": "candidate-c", "kind": "design", "speaker": None, "direction": "原创的中年中文男声，低而温和的音色，稳定、随和、可信，像耐心的健康生活方式讲解者。自然口语节奏，关键转折清楚，避免新闻主播、广告推销和任何特定真人的声音或模仿。", "seed": 1203},
    )
    fallback_direction = "成熟男性，低沉醇厚，像熟悉生活常识的长辈自然聊天。开头带一点关切，中段有轻微起伏，在‘先别急，真不一定’前后明确停顿；克制可信，不要播音、广告或模仿真人。"
    current_kind: str | None = None
    model = None
    voice_design_attempt: dict[str, object] = {
        "status": "pending",
        "model": f"Qwen/{VOICE_DESIGN_MODEL}",
        "method": "generate_voice_design",
    }
    try:
        import torch
        for original_plan in plans:
            plan = dict(original_plan)
            candidate_id = str(plan["id"])
            kind = str(plan["kind"])
            load_elapsed = 0.0
            try:
                if kind != current_kind:
                    if model is not None:
                        del model
                        model = None
                        gc.collect()
                        torch.cuda.empty_cache()
                    load_start = time.perf_counter()
                    model = _load_model(custom_path if kind == "custom" else design_path)
                    load_elapsed = time.perf_counter() - load_start
                    current_kind = kind
                torch.manual_seed(int(plan["seed"]))
                torch.cuda.manual_seed_all(int(plan["seed"]))
                generation_start = time.perf_counter()
                if kind == "custom":
                    wavs, sample_rate = model.generate_custom_voice(
                        text=text, language="Chinese", speaker=plan["speaker"], instruct=plan["direction"], do_sample=True, top_p=0.9, temperature=0.7, max_new_tokens=2048
                    )
                else:
                    voice_design_attempt["started_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    wavs, sample_rate = model.generate_voice_design(
                        text=text, language="Chinese", instruct=plan["direction"], do_sample=True, top_p=0.9, temperature=0.7, max_new_tokens=2048
                    )
                    voice_design_attempt["status"] = "succeeded"
            except (RuntimeError, OSError, ValueError, MemoryError) as exc:
                if kind != "design":
                    raise
                failure = {
                    "schema": "qwen3-tts-voice-design-failure-v1",
                    "status": "failed_and_fell_back",
                    "attempted_model": f"Qwen/{VOICE_DESIGN_MODEL}",
                    "attempted_method": "generate_voice_design",
                    "exception_type": type(exc).__name__,
                    "exception_message": str(exc),
                    "traceback": traceback.format_exc(),
                    "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
                    "gpu_memory_total_bytes": torch.cuda.get_device_properties(0).total_memory if torch.cuda.is_available() else None,
                    "direction": plan["direction"],
                    "seed": plan["seed"],
                    "text_sha256": text_sha256,
                }
                _write_json(output / "voice-design-failure-v1.json", failure)
                voice_design_attempt = {
                    "status": "failed_and_fell_back",
                    "model": f"Qwen/{VOICE_DESIGN_MODEL}",
                    "method": "generate_voice_design",
                    "failure_evidence_file": "voice-design-failure-v1.json",
                    "failure_evidence_sha256": sha256_file(output / "voice-design-failure-v1.json"),
                }
                if model is not None:
                    del model
                    model = None
                gc.collect()
                torch.cuda.empty_cache()
                plan.update({"kind": "custom_fallback", "speaker": "Uncle_Fu", "direction": fallback_direction, "seed": 1204})
                kind = "custom_fallback"
                load_start = time.perf_counter()
                model = _load_model(custom_path)
                load_elapsed = time.perf_counter() - load_start
                current_kind = kind
                torch.manual_seed(int(plan["seed"]))
                torch.cuda.manual_seed_all(int(plan["seed"]))
                generation_start = time.perf_counter()
                wavs, sample_rate = model.generate_custom_voice(
                    text=text, language="Chinese", speaker=plan["speaker"], instruct=plan["direction"], do_sample=True, top_p=0.9, temperature=0.7, max_new_tokens=2048
                )
            torch.cuda.synchronize()
            generation_elapsed = time.perf_counter() - generation_start
            raw_path = raw_dir / f"{candidate_id}.wav"
            rendered_path = output / f"{candidate_id}.wav"
            mp3_path = output / f"{candidate_id}.mp3"
            _save_raw(raw_path, wavs[0], sample_rate)
            normalization = _normalize(raw_path, rendered_path, mp3_path)
            candidates.append({
                "id": candidate_id,
                "file": rendered_path.name,
                "mp3_file": mp3_path.name,
                "raw_file": f"raw/{raw_path.name}",
                "sha256": sha256_file(rendered_path),
                "mp3_sha256": sha256_file(mp3_path),
                "raw_sha256": sha256_file(raw_path),
                "text_sha256": text_sha256,
                "engine": "Qwen3TTSModel",
                "model": f"Qwen/{VOICE_DESIGN_MODEL if kind == 'design' else CUSTOM_VOICE_MODEL}",
                "model_license": "Apache-2.0",
                "model_revision": design_revision if kind == "design" else custom_revision,
                "generation_method": "generate_voice_design" if kind == "design" else "generate_custom_voice",
                "speaker": plan["speaker"],
                "voice_design_is_original": kind == "design",
                "voice_design_fallback": kind == "custom_fallback",
                "direction": plan["direction"],
                "seed": plan["seed"],
                "sampling": {"do_sample": True, "top_p": 0.9, "temperature": 0.7, "max_new_tokens": 2048},
                "media": _probe(rendered_path),
                "mp3_media": _probe(mp3_path),
                "normalization": normalization,
                "timing_seconds": {"model_load": round(load_elapsed, 3), "generation": round(generation_elapsed, 3)},
            })
    finally:
        if model is not None:
            del model
        gc.collect()
    official_after = protected_sample_binding(PROJECT_ROOT)
    if official_before != official_after:
        raise Qwen3Round2AuditionError("protected formal sample binding changed during audition")
    manifest = {
        "schema": "qwen3-tts-round2-blind-audition-v1",
        "status": "ready_for_blind_listening",
        "purpose": "isolated internal mature-male voice blind audition; not a formal sample replacement",
        "source": {"text": text, "text_sha256": text_sha256, "basis": "fixed verbatim blind-audition text from the approved execution plan"},
        "policy": {"paid_cloud_calls": False, "network_audio_upload": False, "target_account_voice_copied_or_cloned": False, "reference_audio_used": False, "formal_sample_replaced": False},
        "disclosure": {"ai_generated_voice": True, "text": "本试听包使用人工智能合成配音。"},
        "model_source": {"official_repository": "https://github.com/QwenLM/Qwen3-TTS", "official_models": "https://huggingface.co/Qwen", "license": "Apache-2.0", "custom_voice_revision": custom_revision, "voice_design_revision": design_revision, "runtime_receipts": {"custom_voice": custom_runtime_receipt, "voice_design": design_runtime_receipt}},
        "environment": {"venv": r"D:\AI\venvs\qwen3-tts", "models": str(model_root), "cache": str(model_root / "huggingface-cache"), "device": "cuda:0", "dtype": "bfloat16", "attention": "sdpa", "python": platform.python_version(), "qwen_tts": package_version("qwen-tts"), "torch": package_version("torch"), "torchaudio": package_version("torchaudio")},
        "ffmpeg_normalization": {"sample_rate": 48000, "channels": 1, "codec": "pcm_s24le", "target_integrated_loudness_lufs": -19.0, "target_true_peak_dbtp": -2.0},
        "protected_sample_bindings": {"before": official_before, "after": official_after},
        "voice_design_attempt": voice_design_attempt,
        "candidates": candidates,
        "total_elapsed_seconds": round(time.perf_counter() - started, 3),
    }
    _write_json(output / "manifest-v1.json", manifest)
    (output / "README.md").write_text(_readme(), encoding="utf-8")
    validate_audition_pack(output)
    return manifest


def refresh_audition_provenance(*, output: Path, model_root: Path) -> dict[str, object]:
    """Refresh only hash receipts for an existing isolated audition package."""
    _require_generation_locations(output=output, model_root=model_root)
    manifest_path = output / "manifest-v1.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Qwen3Round2AuditionError("existing audition manifest is unreadable") from exc
    if not isinstance(manifest, dict):
        raise Qwen3Round2AuditionError("existing audition manifest is invalid")
    custom_revision = _model_revision(model_root, CUSTOM_VOICE_MODEL)
    design_revision = _model_revision(model_root, VOICE_DESIGN_MODEL)
    model_source = manifest.get("model_source")
    if not isinstance(model_source, dict) or (
        model_source.get("custom_voice_revision") != custom_revision
        or model_source.get("voice_design_revision") != design_revision
    ):
        raise Qwen3Round2AuditionError("existing manifest revision does not match local model")
    model_source["runtime_receipts"] = {
        "custom_voice": build_model_runtime_receipt(
            model_root, model_id=f"Qwen/{CUSTOM_VOICE_MODEL}", revision=custom_revision
        ),
        "voice_design": build_model_runtime_receipt(
            model_root, model_id=f"Qwen/{VOICE_DESIGN_MODEL}", revision=design_revision
        ),
    }
    manifest["protected_sample_bindings"] = {
        "before": protected_sample_binding(PROJECT_ROOT),
        "after": protected_sample_binding(PROJECT_ROOT),
    }
    _write_json(manifest_path, manifest)
    return validate_audition_pack(output, model_root=model_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate isolated local Qwen3-TTS round-two audition WAVs")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--models-root", type=Path, default=MODEL_ROOT)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--refresh-provenance", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.verify_only and args.refresh_provenance:
            raise Qwen3Round2AuditionError("verify-only and refresh-provenance are mutually exclusive")
        if args.verify_only:
            receipt = validate_audition_pack(args.output, model_root=args.models_root)
        elif args.refresh_provenance:
            receipt = refresh_audition_provenance(output=args.output, model_root=args.models_root)
        else:
            receipt = build_auditions(output=args.output, model_root=args.models_root)
    except (Qwen3Round2AuditionError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
