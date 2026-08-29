"""Generate the selected round-two voice as an isolated full-script review pack.

This command never edits or replaces the formal sample.  It resolves the
human-selected blind label by byte hash, generates only an original Qwen3
VoiceDesign voice, and keeps the result under ``qwen3-round3-fullscript``.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from typing import Any, Mapping


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.qwen3_round2_audition import (  # noqa: E402
    Qwen3Round2AuditionError,
    _probe_audio,
    build_model_runtime_receipt,
    protected_sample_binding,
    sha256_file,
    sha256_text,
)


class Qwen3Round3Error(ValueError):
    """The selected full-script request or its output is unsafe or invalid."""


MODEL_ROOT = Path(r"D:\AI\models\qwen3-tts")
VOICE_DESIGN_MODEL_DIR = "Qwen3-TTS-12Hz-1.7B-VoiceDesign"
VOICE_DESIGN_MODEL_ID = f"Qwen/{VOICE_DESIGN_MODEL_DIR}"
ROUND2_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "voice-auditions"
    / "qwen3-round2"
)
DEFAULT_OUTPUT = ROUND2_ROOT.parent / "qwen3-round3-fullscript"
SELECTED_BLIND_LABEL = "试听-02"
HUMAN_RANKING = ("试听-02", "试听-03", "试听-01")
FULLSCRIPT_TEXT = (
    "你是不是也有过这种时候？中午饭刚吃完，眼皮就开始打架。很多人第一反应就是："
    "是不是这顿饭吃错了？先别急，真不一定。昨晚没睡踏实，上午又一直坐着，人到了中午，"
    "本来就容易没精神。所以，先别急着给自己下结论。连续记上三天：昨晚睡得怎么样，"
    "吃了什么，上午动没动。把这几件事放在一起看，通常更容易找到线索。"
    "如果白天总是犯困、原因不清楚，或者已经影响生活，最好咨询医生或医疗专业人员。"
)
VOICE_DIRECTION = (
    "原创的中年中文男声，低而温和，稳定、随和、可信，像在跟一个熟人解释生活里的健康常识，"
    "不是照稿念。开头带一点关切；‘先别急’前后留短停顿；列出三项时自然分组；结尾提醒稍慢、"
    "克制收住。避免新闻主播、广告推销、夸张表演或模仿任何真人。"
)
SEED = 1203
ALLOWED_FILES = frozenset(
    {
        "AI-披露.txt",
        "manifest-v1.json",
        "script-v1.txt",
        "selection-receipt-v1.json",
        "selected-02-fullscript.mp3",
        "selected-02-fullscript.wav",
        "raw",
    }
)


def generation_options() -> dict[str, object]:
    """Return the bounded sampling contract used for the full-script model call."""
    return {
        "do_sample": True,
        "top_p": 0.9,
        "temperature": 0.7,
        "max_new_tokens": 1024,
    }


def _load_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Qwen3Round3Error(f"cannot read valid JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise Qwen3Round3Error(f"JSON root must be an object: {path.name}")
    return payload


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        detail = completed.stderr or completed.stdout or "command failed"
        raise Qwen3Round3Error(detail.strip())
    return completed


def _safe_file(root: Path, value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise Qwen3Round3Error(f"{label} path is invalid")
    relative = Path(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise Qwen3Round3Error(f"{label} path must be relative")
    try:
        root_resolved = root.resolve(strict=True)
        resolved = (root / relative).resolve(strict=True)
        resolved.relative_to(root_resolved)
    except (OSError, ValueError) as exc:
        raise Qwen3Round3Error(f"{label} path escapes package") from exc
    if resolved.is_symlink() or not resolved.is_file():
        raise Qwen3Round3Error(f"{label} must be a regular file")
    return resolved


def require_generation_locations(*, output: Path, model_root: Path) -> None:
    actual_output = Path(output).resolve(strict=False)
    expected_output = DEFAULT_OUTPUT.resolve(strict=False)
    if actual_output != expected_output:
        raise Qwen3Round3Error(
            f"only permitted output is {expected_output}; received {actual_output}"
        )
    actual_models = Path(model_root).resolve(strict=False)
    expected_models = MODEL_ROOT.resolve(strict=False)
    if actual_models != expected_models:
        raise Qwen3Round3Error(
            f"models and caches must remain at {expected_models}; received {actual_models}"
        )


def resolve_selected_candidate(round2_root: Path) -> dict[str, object]:
    """Resolve blind label 02 to its source candidate using independent hashes."""
    manifest = _load_json(round2_root / "manifest-v1.json")
    review = _load_json(round2_root / "blind-review-receipt-v1.json")
    delivery_hashes = _load_json(round2_root / "blind-delivery" / "hashes-v1.json")
    policy = manifest.get("policy")
    if not isinstance(policy, Mapping) or policy.get("reference_audio_used") is not False:
        raise Qwen3Round3Error("round-two reference-audio policy is invalid")
    if policy.get("target_account_voice_copied_or_cloned") is not False:
        raise Qwen3Round3Error("round-two target-account voice policy is invalid")

    playbacks = review.get("playbacks")
    public_playbacks = delivery_hashes.get("playbacks")
    candidates = manifest.get("candidates")
    if not all(isinstance(value, list) for value in (playbacks, public_playbacks, candidates)):
        raise Qwen3Round3Error("round-two selection data is invalid")
    internal = next(
        (item for item in playbacks if item.get("blind_label") == SELECTED_BLIND_LABEL),
        None,
    )
    public = next(
        (item for item in public_playbacks if item.get("blind_label") == SELECTED_BLIND_LABEL),
        None,
    )
    if not isinstance(internal, Mapping) or not isinstance(public, Mapping):
        raise Qwen3Round3Error("selected blind label is missing")
    delivery = _safe_file(
        round2_root / "blind-delivery", public.get("file"), "selected blind delivery"
    )
    source = _safe_file(round2_root, internal.get("source_mp3_file"), "selected source")
    expected_hash = internal.get("mp3_sha256")
    if (
        not isinstance(expected_hash, str)
        or public.get("mp3_sha256") != expected_hash
        or sha256_file(delivery) != expected_hash
        or sha256_file(source) != expected_hash
    ):
        raise Qwen3Round3Error("selected blind audio hash mapping is invalid")
    candidate = next(
        (item for item in candidates if item.get("mp3_file") == internal.get("source_mp3_file")),
        None,
    )
    if not isinstance(candidate, Mapping):
        raise Qwen3Round3Error("selected source candidate is missing")
    if (
        candidate.get("id") != "candidate-c"
        or candidate.get("generation_method") != "generate_voice_design"
        or candidate.get("voice_design_is_original") is not True
        or candidate.get("voice_design_fallback") is not False
        or candidate.get("model") != VOICE_DESIGN_MODEL_ID
    ):
        raise Qwen3Round3Error("blind winner is not the approved original VoiceDesign candidate")
    return {
        "blind_label": SELECTED_BLIND_LABEL,
        "ranking": list(HUMAN_RANKING),
        "candidate_id": candidate["id"],
        "generation_method": candidate["generation_method"],
        "voice_design_is_original": True,
        "reference_audio_used": False,
        "round2_mp3_sha256": expected_hash,
        "round2_manifest_sha256": sha256_file(round2_root / "manifest-v1.json"),
        "round2_review_receipt_sha256": sha256_file(
            round2_root / "blind-review-receipt-v1.json"
        ),
        "selection_received_on": "2026-08-29",
        "selection_was_blind": True,
    }


def _configure_cache(model_root: Path) -> None:
    cache = model_root / "huggingface-cache"
    os.environ["HF_HOME"] = str(cache)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(cache / "hub")
    os.environ["TRANSFORMERS_CACHE"] = str(cache / "transformers")
    os.environ["TORCH_HOME"] = str(model_root / "torch-cache")
    os.environ["TEMP"] = r"D:\AI\tmp"
    os.environ["TMP"] = r"D:\AI\tmp"


def _loudnorm_stats(path: Path) -> dict[str, float]:
    completed = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-19:TP=-2:LRA=7:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    blocks = re.findall(r'\{\s*"input_i".*?\}', completed.stderr, flags=re.DOTALL)
    if not blocks:
        raise Qwen3Round3Error("FFmpeg loudnorm did not return statistics")
    parsed = json.loads(blocks[-1])
    return {key: float(parsed[key]) for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}


def _normalize(raw_path: Path, wav_path: Path, mp3_path: Path) -> dict[str, float]:
    first = _loudnorm_stats(raw_path)
    graph = (
        "loudnorm=I=-19:TP=-2:LRA=7:"
        f"measured_I={first['input_i']}:measured_TP={first['input_tp']}:"
        f"measured_LRA={first['input_lra']}:measured_thresh={first['input_thresh']}:"
        f"offset={first['target_offset']}:linear=true:print_format=summary"
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-nostdin",
            "-i",
            str(raw_path),
            "-map_metadata",
            "-1",
            "-af",
            graph,
            "-ar",
            "48000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s24le",
            str(wav_path),
        ]
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-nostdin",
            "-i",
            str(wav_path),
            "-map_metadata",
            "-1",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(mp3_path),
        ]
    )
    final = _loudnorm_stats(wav_path)
    return {
        "target_integrated_loudness_lufs": -19.0,
        "target_true_peak_dbtp": -2.0,
        "measured_integrated_loudness_lufs": final["input_i"],
        "measured_true_peak_dbtp": final["input_tp"],
    }


def _load_model(model_path: Path):
    import torch
    from qwen_tts import Qwen3TTSModel

    if not torch.cuda.is_available():
        raise Qwen3Round3Error("CUDA PyTorch is required; refusing CPU fallback")
    return Qwen3TTSModel.from_pretrained(
        str(model_path),
        device_map="cuda:0",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )


def _save_raw(path: Path, wav: Any, sample_rate: int) -> None:
    import soundfile as sf

    sf.write(path, wav, sample_rate, subtype="PCM_24")


def validate_fullscript_pack(output: Path) -> dict[str, object]:
    output = Path(output)
    if output.resolve(strict=False) != DEFAULT_OUTPUT.resolve(strict=False):
        raise Qwen3Round3Error("full-script pack must remain in its isolated directory")
    if output.is_symlink() or not output.is_dir():
        raise Qwen3Round3Error("full-script pack directory is missing or unsafe")
    if {item.name for item in output.iterdir()} != ALLOWED_FILES:
        raise Qwen3Round3Error("full-script pack file set is invalid")
    raw_dir = output / "raw"
    if raw_dir.is_symlink() or not raw_dir.is_dir():
        raise Qwen3Round3Error("raw directory is missing or unsafe")
    if {item.name for item in raw_dir.iterdir()} != {"selected-02-fullscript.wav"}:
        raise Qwen3Round3Error("raw directory file set is invalid")

    manifest = _load_json(output / "manifest-v1.json")
    selection = _load_json(output / "selection-receipt-v1.json")
    current_selection = resolve_selected_candidate(ROUND2_ROOT)
    if selection != current_selection:
        raise Qwen3Round3Error("human selection receipt does not match round two")
    source = manifest.get("source")
    policy = manifest.get("policy")
    model = manifest.get("model")
    audio = manifest.get("audio")
    bindings = manifest.get("protected_sample_bindings")
    if (
        manifest.get("schema") != "qwen3-tts-round3-selected-fullscript-v1"
        or manifest.get("status") != "ready_for_human_review"
        or not isinstance(source, Mapping)
        or source.get("text") != FULLSCRIPT_TEXT
        or source.get("text_sha256") != sha256_text(FULLSCRIPT_TEXT)
        or source.get("direction") != VOICE_DIRECTION
        or not isinstance(policy, Mapping)
        or set(policy)
        != {
            "paid_cloud_calls",
            "network_audio_upload",
            "target_account_voice_copied_or_cloned",
            "reference_audio_used",
            "formal_sample_replaced",
        }
        or any(value is not False for value in policy.values())
        or not isinstance(model, Mapping)
        or model.get("id") != VOICE_DESIGN_MODEL_ID
        or model.get("generation_method") != "generate_voice_design"
        or model.get("license") != "Apache-2.0"
        or not isinstance(audio, Mapping)
        or not isinstance(bindings, Mapping)
    ):
        raise Qwen3Round3Error("full-script manifest contract is invalid")
    if (output / "script-v1.txt").read_text(encoding="utf-8") != FULLSCRIPT_TEXT + "\n":
        raise Qwen3Round3Error("full-script text artifact changed")
    if (output / "AI-披露.txt").read_text(encoding="utf-8").strip() != "本整稿试听使用人工智能合成配音。":
        raise Qwen3Round3Error("AI disclosure is invalid")

    expected_runtime = build_model_runtime_receipt(
        MODEL_ROOT,
        model_id=VOICE_DESIGN_MODEL_ID,
        revision=str(model.get("revision")),
    )
    if model.get("runtime_receipt") != expected_runtime:
        raise Qwen3Round3Error("VoiceDesign runtime receipt changed")
    current_binding = protected_sample_binding(PROJECT_ROOT)
    if bindings.get("before") != current_binding or bindings.get("after") != current_binding:
        raise Qwen3Round3Error("formal sample binding changed")

    raw = _safe_file(output, audio.get("raw_file"), "raw audio")
    wav = _safe_file(output, audio.get("wav_file"), "normalized WAV")
    mp3 = _safe_file(output, audio.get("mp3_file"), "portable MP3")
    if (
        audio.get("raw_sha256") != sha256_file(raw)
        or audio.get("wav_sha256") != sha256_file(wav)
        or audio.get("mp3_sha256") != sha256_file(mp3)
    ):
        raise Qwen3Round3Error("full-script audio hash changed")
    wav_media = _probe_audio(wav)
    mp3_media = _probe_audio(mp3)
    if (
        wav_media.get("sample_rate") != 48000
        or wav_media.get("channels") != 1
        or wav_media.get("codec") != "pcm_s24le"
        or mp3_media.get("sample_rate") != 48000
        or mp3_media.get("channels") != 1
        or mp3_media.get("codec") != "mp3"
    ):
        raise Qwen3Round3Error("full-script media format is invalid")
    metrics = _loudnorm_stats(wav)
    if abs(metrics["input_i"] - (-19.0)) > 0.5 or metrics["input_tp"] > -1.5:
        raise Qwen3Round3Error("full-script loudness is outside review limits")
    return {
        "status": "ready_for_human_review",
        "selected_blind_label": selection["blind_label"],
        "formal_sample_replaced": False,
        "duration_seconds": wav_media["duration_seconds"],
        "integrated_loudness_lufs": metrics["input_i"],
        "true_peak_dbtp": metrics["input_tp"],
        "wav_sha256": audio["wav_sha256"],
        "mp3_sha256": audio["mp3_sha256"],
    }


def build_fullscript_pack(*, output: Path, model_root: Path) -> dict[str, object]:
    require_generation_locations(output=output, model_root=model_root)
    if output.exists():
        raise Qwen3Round3Error("output already exists; refusing to overwrite full-script review")
    model_path = model_root / VOICE_DESIGN_MODEL_DIR
    if not model_path.is_dir():
        raise Qwen3Round3Error("official local VoiceDesign model directory is missing")
    selection = resolve_selected_candidate(ROUND2_ROOT)
    round2_manifest = _load_json(ROUND2_ROOT / "manifest-v1.json")
    round2_source = round2_manifest.get("model_source")
    if not isinstance(round2_source, Mapping):
        raise Qwen3Round3Error("round-two model source is invalid")
    revision = round2_source.get("voice_design_revision")
    if not isinstance(revision, str):
        raise Qwen3Round3Error("round-two VoiceDesign revision is missing")
    _configure_cache(model_root)
    runtime_receipt = build_model_runtime_receipt(
        model_root, model_id=VOICE_DESIGN_MODEL_ID, revision=revision
    )
    before = protected_sample_binding(PROJECT_ROOT)

    output.mkdir(parents=True)
    raw_dir = output / "raw"
    raw_dir.mkdir()
    raw_path = raw_dir / "selected-02-fullscript.wav"
    wav_path = output / "selected-02-fullscript.wav"
    mp3_path = output / "selected-02-fullscript.mp3"
    started = time.perf_counter()
    model_instance = None
    try:
        import torch

        model_instance = _load_model(model_path)
        torch.manual_seed(SEED)
        torch.cuda.manual_seed_all(SEED)
        generation_started = time.perf_counter()
        wavs, sample_rate = model_instance.generate_voice_design(
            text=FULLSCRIPT_TEXT,
            language="Chinese",
            instruct=VOICE_DIRECTION,
            **generation_options(),
        )
        torch.cuda.synchronize()
        generation_seconds = time.perf_counter() - generation_started
        _save_raw(raw_path, wavs[0], sample_rate)
    finally:
        if model_instance is not None:
            del model_instance
        gc.collect()
    normalization = _normalize(raw_path, wav_path, mp3_path)
    after = protected_sample_binding(PROJECT_ROOT)
    if before != after:
        raise Qwen3Round3Error("formal sample binding changed during full-script generation")

    (output / "script-v1.txt").write_text(FULLSCRIPT_TEXT + "\n", encoding="utf-8")
    (output / "AI-披露.txt").write_text(
        "本整稿试听使用人工智能合成配音。\n", encoding="utf-8"
    )
    _write_json(output / "selection-receipt-v1.json", selection)
    manifest = {
        "schema": "qwen3-tts-round3-selected-fullscript-v1",
        "status": "ready_for_human_review",
        "purpose": "human-selected voice 02 full-script review; not a formal sample replacement",
        "selection": selection,
        "source": {
            "text": FULLSCRIPT_TEXT,
            "text_sha256": sha256_text(FULLSCRIPT_TEXT),
            "direction": VOICE_DIRECTION,
            "meaning_basis": "conversational rewrite of sample-003-2p5d transcript with its medical safety footer retained",
        },
        "policy": {
            "paid_cloud_calls": False,
            "network_audio_upload": False,
            "target_account_voice_copied_or_cloned": False,
            "reference_audio_used": False,
            "formal_sample_replaced": False,
        },
        "disclosure": {
            "ai_generated_voice": True,
            "text": "本整稿试听使用人工智能合成配音。",
        },
        "model": {
            "id": VOICE_DESIGN_MODEL_ID,
            "revision": revision,
            "license": "Apache-2.0",
            "generation_method": "generate_voice_design",
            "runtime_receipt": runtime_receipt,
            "seed": SEED,
            "sampling": generation_options(),
        },
        "environment": {
            "venv": r"D:\AI\venvs\qwen3-tts",
            "models": str(model_root),
            "device": "cuda:0",
            "dtype": "bfloat16",
            "attention": "sdpa",
            "python": platform.python_version(),
        },
        "audio": {
            "raw_file": "raw/selected-02-fullscript.wav",
            "wav_file": "selected-02-fullscript.wav",
            "mp3_file": "selected-02-fullscript.mp3",
            "raw_sha256": sha256_file(raw_path),
            "wav_sha256": sha256_file(wav_path),
            "mp3_sha256": sha256_file(mp3_path),
            "wav_media": _probe_audio(wav_path),
            "mp3_media": _probe_audio(mp3_path),
            "normalization": normalization,
        },
        "protected_sample_bindings": {"before": before, "after": after},
        "timing_seconds": {
            "generation": round(generation_seconds, 3),
            "total": round(time.perf_counter() - started, 3),
        },
    }
    _write_json(output / "manifest-v1.json", manifest)
    return validate_fullscript_pack(output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the human-selected Qwen3 VoiceDesign full-script review"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--models-root", type=Path, default=MODEL_ROOT)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        receipt = (
            validate_fullscript_pack(args.output)
            if args.verify_only
            else build_fullscript_pack(output=args.output, model_root=args.models_root)
        )
    except (Qwen3Round3Error, Qwen3Round2AuditionError, OSError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
