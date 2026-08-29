"""Generate the selected round-two voice as an isolated full-script review pack.

This command never edits or replaces the formal sample.  It resolves the
human-selected blind label by byte hash, generates only an original Qwen3
VoiceDesign voice, and keeps the result under ``qwen3-round3-fullscript``.
"""

from __future__ import annotations

import argparse
import gc
from importlib.metadata import PackageNotFoundError, version as package_version
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
from typing import Any, Mapping
import unicodedata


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
ASR_MODEL_ID = "Systran/faster-whisper-small"
ASR_MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
ASR_MODEL_REPO_ROOT = Path(
    r"D:\AI\models\faster-whisper\models--Systran--faster-whisper-small"
)
ASR_MODEL_ROOT = (
    ASR_MODEL_REPO_ROOT
    / "snapshots"
    / ASR_MODEL_REVISION
)
ASR_MODEL_FILES = {
    "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}
APPROVED_ASR_RUNTIME_VERSIONS = {
    "faster-whisper": "1.1.0",
    "ctranslate2": "4.7.1",
}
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
        "asr-receipt-v1.json",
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


def normalize_asr_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(
        character.lower()
        for character in normalized
        if not unicodedata.category(character).startswith(("P", "Z"))
    )


def current_asr_runtime_versions() -> dict[str, str]:
    """Read and enforce the local ASR wrapper and native inference versions."""
    installed: dict[str, str] = {}
    for package, approved in APPROVED_ASR_RUNTIME_VERSIONS.items():
        try:
            actual = package_version(package)
        except PackageNotFoundError as exc:
            raise Qwen3Round3Error(f"ASR runtime package is unavailable: {package}") from exc
        if actual != approved:
            raise Qwen3Round3Error(
                f"ASR runtime version changed for {package}: expected {approved}, got {actual}"
            )
        installed[package] = actual
    return installed


def asr_model_file_receipts(
    *,
    repo_root: Path | None = None,
    snapshot_root: Path | None = None,
    expected_files: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Bind approved HF snapshot links to regular files inside their own repo."""
    repo_root = Path(repo_root if repo_root is not None else ASR_MODEL_REPO_ROOT)
    snapshot_root = Path(snapshot_root if snapshot_root is not None else ASR_MODEL_ROOT)
    expected_files = expected_files if expected_files is not None else ASR_MODEL_FILES
    reject_reparse_points(repo_root, "ASR model repository")
    reject_reparse_points(snapshot_root, "ASR model snapshot")
    try:
        approved_root = repo_root.resolve(strict=True)
        approved_snapshot = snapshot_root.resolve(strict=True)
        approved_snapshot.relative_to(approved_root)
    except (OSError, ValueError) as exc:
        raise Qwen3Round3Error("ASR snapshot is outside approved ASR model root") from exc

    receipts: list[dict[str, str]] = []
    for name, digest in expected_files.items():
        relative = Path(name)
        if relative.is_absolute() or any(
            part in {"", ".", ".."} for part in relative.parts
        ):
            raise Qwen3Round3Error("ASR model file path is invalid")
        snapshot_file = snapshot_root / relative
        try:
            os.lstat(snapshot_file)
            resolved = snapshot_file.resolve(strict=True)
            resolved_relative = resolved.relative_to(approved_root)
            details = os.stat(resolved)
        except ValueError as exc:
            raise Qwen3Round3Error(
                "ASR model file resolves outside approved ASR model root"
            ) from exc
        except OSError as exc:
            raise Qwen3Round3Error("cannot inspect ASR model file") from exc
        if not stat.S_ISREG(details.st_mode):
            raise Qwen3Round3Error("ASR model target must be a regular file")
        if sha256_file(snapshot_file) != digest:
            raise Qwen3Round3Error("ASR model file hash changed")
        receipts.append(
            {
                "relative_path": relative.as_posix(),
                "resolved_relative_path": resolved_relative.as_posix(),
                "sha256": digest,
            }
        )
    return receipts


def build_asr_receipt(
    *,
    audio_sha256: str,
    recognized_text: str,
    segments: list[dict[str, object]],
) -> dict[str, object]:
    runtime_versions = current_asr_runtime_versions()
    model_files = asr_model_file_receipts()
    expected_normalized = normalize_asr_text(FULLSCRIPT_TEXT)
    recognized_normalized = normalize_asr_text(recognized_text)
    text_match = recognized_normalized == expected_normalized
    return {
        "schema": "qwen3-tts-round3-local-asr-receipt-v1",
        "status": (
            "auxiliary_text_completeness_check_passed"
            if text_match
            else "auxiliary_text_completeness_check_failed"
        ),
        "model": {
            "id": ASR_MODEL_ID,
            "revision": ASR_MODEL_REVISION,
            "faster_whisper_version": runtime_versions["faster-whisper"],
            "ctranslate2_version": runtime_versions["ctranslate2"],
            "device": "cpu",
            "compute_type": "int8",
            "language": "zh",
            "model_files": model_files,
        },
        "source_audio": {
            "file": "selected-02-fullscript.mp3",
            "sha256": audio_sha256,
        },
        "expected_text_sha256": sha256_text(FULLSCRIPT_TEXT),
        "recognized_text": recognized_text,
        "recognized_text_sha256": sha256_text(recognized_text),
        "normalized_expected_sha256": sha256_text(expected_normalized),
        "normalized_recognized_sha256": sha256_text(recognized_normalized),
        "text_match": text_match,
        "segments": segments,
        "machine_check_boundary": {
            "checks": "离线 ASR 用于辅助发现明显漏读、增读或内容错位。",
            "does_not_prove": "该检查不证明中文读音、自然度、气口、音色稳定性或主观质量。",
        },
    }


def _require_pack_or_staging_location(output: Path) -> Path:
    output = Path(os.path.abspath(output))
    expected = Path(os.path.abspath(DEFAULT_OUTPUT))
    allowed_staging = (
        output.parent == expected.parent
        and output.name.startswith(f".{expected.name}.staging-")
    )
    if output != expected and not allowed_staging:
        raise Qwen3Round3Error("ASR receipt output is outside the owned full-script pack")
    reject_reparse_points(output.parent, "ASR pack parent")
    if output.exists():
        reject_reparse_points(output, "ASR pack")
    return output


def record_asr_receipt(output: Path) -> dict[str, object]:
    """Run local-only ASR and bind its auxiliary transcript to the selected MP3."""
    output = _require_pack_or_staging_location(output)
    receipt_path = output / "asr-receipt-v1.json"
    if receipt_path.exists():
        raise Qwen3Round3Error("ASR receipt already exists; refusing to overwrite it")
    audio = _safe_file(output, "selected-02-fullscript.mp3", "ASR source audio")
    current_asr_runtime_versions()
    asr_model_file_receipts()

    from faster_whisper import WhisperModel

    model = WhisperModel(
        str(ASR_MODEL_ROOT), device="cpu", compute_type="int8", local_files_only=True
    )
    generated, _ = model.transcribe(
        str(audio), language="zh", beam_size=5, vad_filter=True
    )
    segments = [
        {
            "start_seconds": round(float(segment.start), 2),
            "end_seconds": round(float(segment.end), 2),
            "text": segment.text.strip(),
        }
        for segment in generated
    ]
    recognized = "".join(str(segment["text"]) for segment in segments)
    receipt = build_asr_receipt(
        audio_sha256=sha256_file(audio),
        recognized_text=recognized,
        segments=segments,
    )
    _write_json(receipt_path, receipt)
    if receipt["text_match"] is not True:
        raise Qwen3Round3Error("local ASR found a full-script content mismatch")
    return receipt


def _record_asr_in_project_environment(output: Path) -> None:
    python = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not python.is_file():
        raise Qwen3Round3Error("project Python for local ASR is unavailable")
    _run(
        [
            str(python),
            str(Path(__file__).resolve()),
            "--record-asr-only",
            "--output",
            str(output),
        ]
    )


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


def reject_reparse_points(path: Path, label: str) -> None:
    """Reject symlinks, Windows junctions, and other reparse points in a path."""
    current = Path(os.path.abspath(path))
    candidates = (current, *current.parents)
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            details = os.lstat(candidate)
        except OSError as exc:
            raise Qwen3Round3Error(f"cannot inspect {label} path") from exc
        attributes = int(getattr(details, "st_file_attributes", 0))
        reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
        if stat.S_ISLNK(details.st_mode) or attributes & reparse_flag:
            raise Qwen3Round3Error(f"{label} path contains a reparse point")


def run_staged_build(
    final: Path,
    builder: Any,
    validator: Any | None = None,
) -> Path:
    """Build in an owned sibling directory and promote only after validation."""
    final = Path(final)
    if final.exists():
        raise Qwen3Round3Error("output already exists; refusing to overwrite full-script review")
    final.parent.mkdir(parents=True, exist_ok=True)
    reject_reparse_points(final.parent, "staging parent")
    staging = final.parent / f".{final.name}.staging-{os.getpid()}-{time.time_ns()}"
    if staging.exists():
        raise Qwen3Round3Error("owned staging directory already exists")
    staging.mkdir()
    try:
        builder(staging)
        if validator is not None:
            validator(staging)
        if not staging.is_dir() or staging.is_symlink() or final.exists():
            raise Qwen3Round3Error("staged full-script output is unsafe")
        staging.replace(final)
        return final
    except BaseException:
        expected_prefix = f".{final.name}.staging-"
        if (
            staging.exists()
            and staging.parent == final.parent
            and staging.name.startswith(expected_prefix)
        ):
            shutil.rmtree(staging)
        raise


def _safe_file(root: Path, value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise Qwen3Round3Error(f"{label} path is invalid")
    relative = Path(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise Qwen3Round3Error(f"{label} path must be relative")
    reject_reparse_points(root, label)
    reject_reparse_points(root / relative, label)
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
    actual_output = Path(os.path.abspath(output))
    expected_output = Path(os.path.abspath(DEFAULT_OUTPUT))
    if actual_output != expected_output:
        raise Qwen3Round3Error(
            f"only permitted output is {expected_output}; received {actual_output}"
        )
    reject_reparse_points(actual_output, "full-script output")
    actual_models = Path(os.path.abspath(model_root))
    expected_models = Path(os.path.abspath(MODEL_ROOT))
    if actual_models != expected_models:
        raise Qwen3Round3Error(
            f"models and caches must remain at {expected_models}; received {actual_models}"
        )
    reject_reparse_points(actual_models, "model root")


def reject_runtime_receipt_reparse(
    model_root: Path, receipt: Mapping[str, object]
) -> None:
    model_id = receipt.get("model_id")
    runtime_files = receipt.get("runtime_files")
    if not isinstance(model_id, str) or not isinstance(runtime_files, list):
        raise Qwen3Round3Error("model runtime receipt paths are invalid")
    model_path = model_root / model_id.removeprefix("Qwen/")
    reject_reparse_points(model_path, "model runtime")
    for entry in runtime_files:
        if not isinstance(entry, Mapping):
            raise Qwen3Round3Error("model runtime receipt file is invalid")
        relative = entry.get("relative_path")
        if not isinstance(relative, str):
            raise Qwen3Round3Error("model runtime receipt file path is invalid")
        reject_reparse_points(model_path / relative, "model runtime file")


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
    internal_matches = [
        item for item in playbacks if item.get("blind_label") == SELECTED_BLIND_LABEL
    ]
    public_matches = [
        item
        for item in public_playbacks
        if item.get("blind_label") == SELECTED_BLIND_LABEL
    ]
    internal = internal_matches[0] if len(internal_matches) == 1 else None
    public = public_matches[0] if len(public_matches) == 1 else None
    if not isinstance(internal, Mapping) or not isinstance(public, Mapping):
        raise Qwen3Round3Error("selected blind label is missing")
    canonical_name = f"{SELECTED_BLIND_LABEL}.mp3"
    if (
        public.get("file") != canonical_name
        or internal.get("blind_mp3_file") != canonical_name
    ):
        raise Qwen3Round3Error("selected canonical blind file is inconsistent")
    labels = [item.get("blind_label") for item in public_playbacks]
    files = [item.get("file") for item in public_playbacks]
    hashes = [item.get("mp3_sha256") for item in public_playbacks]
    if len(labels) != len(set(labels)) or len(files) != len(set(files)) or len(hashes) != len(set(hashes)):
        raise Qwen3Round3Error("blind delivery labels, files, and hashes must be unique")
    delivery = _safe_file(
        round2_root / "blind-delivery", canonical_name, "selected blind delivery"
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
    candidate_matches = [
        item
        for item in candidates
        if item.get("mp3_file") == internal.get("source_mp3_file")
        and item.get("mp3_sha256") == expected_hash
    ]
    candidate = candidate_matches[0] if len(candidate_matches) == 1 else None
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
        "round2_delivery_hashes_sha256": sha256_file(
            round2_root / "blind-delivery" / "hashes-v1.json"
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


def _validate_fullscript_pack_contents(output: Path) -> dict[str, object]:
    output = Path(output)
    reject_reparse_points(output, "full-script pack")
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
    if manifest.get("selection") != selection:
        raise Qwen3Round3Error("manifest selection does not match the human receipt")
    if manifest.get("disclosure") != {
        "ai_generated_voice": True,
        "text": "本整稿试听使用人工智能合成配音。",
    }:
        raise Qwen3Round3Error("AI disclosure is invalid")
    if (output / "script-v1.txt").read_text(encoding="utf-8") != FULLSCRIPT_TEXT + "\n":
        raise Qwen3Round3Error("full-script text artifact changed")
    if (output / "AI-披露.txt").read_text(encoding="utf-8").strip() != "本整稿试听使用人工智能合成配音。":
        raise Qwen3Round3Error("AI disclosure is invalid")

    expected_runtime = build_model_runtime_receipt(
        MODEL_ROOT,
        model_id=VOICE_DESIGN_MODEL_ID,
        revision=str(model.get("revision")),
    )
    reject_runtime_receipt_reparse(MODEL_ROOT, expected_runtime)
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
    raw_media = _probe_audio(raw)
    wav_media = _probe_audio(wav)
    mp3_media = _probe_audio(mp3)
    if (
        audio.get("raw_media") != raw_media
        or audio.get("wav_media") != wav_media
        or audio.get("mp3_media") != mp3_media
    ):
        raise Qwen3Round3Error("recorded media inspection does not match actual audio")
    if (
        raw_media.get("sample_rate") != 24000
        or raw_media.get("channels") != 1
        or raw_media.get("codec") != "pcm_s24le"
        or wav_media.get("sample_rate") != 48000
        or wav_media.get("channels") != 1
        or wav_media.get("codec") != "pcm_s24le"
        or mp3_media.get("sample_rate") != 48000
        or mp3_media.get("channels") != 1
        or mp3_media.get("codec") != "mp3"
        or not 185000 <= int(mp3_media.get("bit_rate", 0)) <= 200000
    ):
        raise Qwen3Round3Error("full-script media format is invalid")
    durations = [
        float(raw_media["duration_seconds"]),
        float(wav_media["duration_seconds"]),
        float(mp3_media["duration_seconds"]),
    ]
    if max(durations) - min(durations) > 0.02:
        raise Qwen3Round3Error("raw, WAV, and MP3 durations do not match")
    metrics = _loudnorm_stats(wav)
    normalization = audio.get("normalization")
    if (
        not isinstance(normalization, Mapping)
        or normalization.get("target_integrated_loudness_lufs") != -19.0
        or normalization.get("target_true_peak_dbtp") != -2.0
        or abs(
            float(normalization.get("measured_integrated_loudness_lufs", 999))
            - metrics["input_i"]
        )
        > 0.1
        or abs(
            float(normalization.get("measured_true_peak_dbtp", 999))
            - metrics["input_tp"]
        )
        > 0.1
    ):
        raise Qwen3Round3Error("recorded media normalization does not match actual audio")
    if abs(metrics["input_i"] - (-19.0)) > 0.5 or metrics["input_tp"] > -1.5:
        raise Qwen3Round3Error("full-script loudness is outside review limits")

    asr_path = _safe_file(output, "asr-receipt-v1.json", "ASR receipt")
    asr = _load_json(asr_path)
    asr_model = asr.get("model")
    asr_source = asr.get("source_audio")
    segments = asr.get("segments")
    expected_normalized = normalize_asr_text(FULLSCRIPT_TEXT)
    recognized = asr.get("recognized_text")
    if (
        asr.get("schema") != "qwen3-tts-round3-local-asr-receipt-v1"
        or asr.get("status") != "auxiliary_text_completeness_check_passed"
        or not isinstance(asr_model, Mapping)
        or asr_model.get("id") != ASR_MODEL_ID
        or asr_model.get("revision") != ASR_MODEL_REVISION
        or asr_model.get("faster_whisper_version")
        != APPROVED_ASR_RUNTIME_VERSIONS["faster-whisper"]
        or asr_model.get("ctranslate2_version")
        != APPROVED_ASR_RUNTIME_VERSIONS["ctranslate2"]
        or asr_model.get("device") != "cpu"
        or asr_model.get("compute_type") != "int8"
        or asr_model.get("language") != "zh"
        or not isinstance(asr_source, Mapping)
        or asr_source.get("file") != audio.get("mp3_file")
        or asr_source.get("sha256") != sha256_file(mp3)
        or asr.get("expected_text_sha256") != sha256_text(FULLSCRIPT_TEXT)
        or not isinstance(recognized, str)
        or asr.get("recognized_text_sha256") != sha256_text(recognized)
        or asr.get("normalized_expected_sha256")
        != sha256_text(expected_normalized)
        or asr.get("normalized_recognized_sha256")
        != sha256_text(normalize_asr_text(recognized))
        or normalize_asr_text(recognized) != expected_normalized
        or asr.get("text_match") is not True
        or not isinstance(segments, list)
        or normalize_asr_text(
            "".join(
                str(segment.get("text", ""))
                for segment in segments
                if isinstance(segment, Mapping)
            )
        )
        != expected_normalized
        or asr.get("machine_check_boundary")
        != {
            "checks": "离线 ASR 用于辅助发现明显漏读、增读或内容错位。",
            "does_not_prove": "该检查不证明中文读音、自然度、气口、音色稳定性或主观质量。",
        }
    ):
        raise Qwen3Round3Error("ASR receipt does not prove text completeness")
    expected_asr_files = asr_model_file_receipts()
    if asr_model.get("model_files") != expected_asr_files:
        raise Qwen3Round3Error("ASR model receipt is invalid")
    if manifest.get("text_qa") != {
        "file": "asr-receipt-v1.json",
        "sha256": sha256_file(asr_path),
        "machine_check_only": True,
    }:
        raise Qwen3Round3Error("manifest ASR receipt binding is invalid")
    return {
        "status": "ready_for_human_review",
        "selected_blind_label": selection["blind_label"],
        "formal_sample_replaced": False,
        "duration_seconds": wav_media["duration_seconds"],
        "integrated_loudness_lufs": metrics["input_i"],
        "true_peak_dbtp": metrics["input_tp"],
        "asr_text_match": True,
        "wav_sha256": audio["wav_sha256"],
        "mp3_sha256": audio["mp3_sha256"],
    }


def validate_fullscript_pack(output: Path) -> dict[str, object]:
    output = Path(output)
    if Path(os.path.abspath(output)) != Path(os.path.abspath(DEFAULT_OUTPUT)):
        raise Qwen3Round3Error("full-script pack must remain in its isolated directory")
    return _validate_fullscript_pack_contents(output)


def _populate_fullscript_pack(
    output: Path,
    *,
    model_root: Path,
    model_path: Path,
    selection: Mapping[str, object],
    revision: str,
    runtime_receipt: Mapping[str, object],
    before: Mapping[str, str],
) -> None:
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
    _record_asr_in_project_environment(output)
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
        "text_qa": {
            "file": "asr-receipt-v1.json",
            "sha256": sha256_file(output / "asr-receipt-v1.json"),
            "machine_check_only": True,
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
            "raw_media": _probe_audio(raw_path),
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


def build_fullscript_pack(*, output: Path, model_root: Path) -> dict[str, object]:
    require_generation_locations(output=output, model_root=model_root)
    if output.exists():
        raise Qwen3Round3Error("output already exists; refusing to overwrite full-script review")
    model_path = model_root / VOICE_DESIGN_MODEL_DIR
    reject_reparse_points(model_path, "VoiceDesign model")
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
    reject_runtime_receipt_reparse(model_root, runtime_receipt)
    before = protected_sample_binding(PROJECT_ROOT)

    def populate(staging: Path) -> None:
        _populate_fullscript_pack(
            staging,
            model_root=model_root,
            model_path=model_path,
            selection=selection,
            revision=revision,
            runtime_receipt=runtime_receipt,
            before=before,
        )

    run_staged_build(
        output,
        populate,
        validator=_validate_fullscript_pack_contents,
    )
    return validate_fullscript_pack(output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the human-selected Qwen3 VoiceDesign full-script review"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--models-root", type=Path, default=MODEL_ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true")
    mode.add_argument("--record-asr-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.record_asr_only:
            receipt = record_asr_receipt(args.output)
        elif args.verify_only:
            receipt = validate_fullscript_pack(args.output)
        else:
            receipt = build_fullscript_pack(
                output=args.output, model_root=args.models_root
            )
    except (
        Qwen3Round3Error,
        Qwen3Round2AuditionError,
        OSError,
        ValueError,
        RuntimeError,
        ImportError,
    ) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
