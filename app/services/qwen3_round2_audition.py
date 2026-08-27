"""Validation contracts for isolated local Qwen3-TTS blind-audition assets.

This module never loads a TTS model and never reads a reference voice.  It
only verifies an audition package after local synthesis, including the hashes
of the two protected, previously-approved sample bindings.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping


SCHEMA = "qwen3-tts-round2-blind-audition-v1"
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
COMMIT_RE = re.compile(r"[0-9a-f]{40}\Z")
POLICY_FALSE_FIELDS = frozenset(
    {
        "formal_sample_replaced",
        "network_audio_upload",
        "paid_cloud_calls",
        "reference_audio_used",
        "target_account_voice_copied_or_cloned",
    }
)
OFFICIAL_REPOSITORY = "https://github.com/QwenLM/Qwen3-TTS"
OFFICIAL_MODELS = "https://huggingface.co/Qwen"
CUSTOM_VOICE_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
VOICE_DESIGN_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
DEFAULT_MODEL_ROOT = Path(r"D:\AI\models\qwen3-tts")
MODEL_RUNTIME_FILES = (
    ".gitattributes",
    "config.json",
    "generation_config.json",
    "merges.txt",
    "model.safetensors",
    "preprocessor_config.json",
    "README.md",
    "tokenizer_config.json",
    "vocab.json",
    "speech_tokenizer/config.json",
    "speech_tokenizer/configuration.json",
    "speech_tokenizer/model.safetensors",
    "speech_tokenizer/preprocessor_config.json",
)
DEFAULT_AUTHORIZED_VOICE_ROOT = Path(
    r"E:\MoneyPrinterTurbo-3期\MoneyPrinterTurbo\09_泛健康日更\work\HC20260821-001\production\v01\03_voice_samples\05_revisions\natural-auditions-20260822\human-reference-20260822\conversational-takes-20260822"
)
AUDITION_TEXT = (
    "你是不是也有过这种时候？中午饭刚吃完，眼皮就开始打架。很多人第一反应就是："
    "是不是这顿饭吃错了？先别急，真不一定。昨晚没睡踏实，上午又一直坐着，人到了中午，"
    "本来就容易没精神。"
)


class Qwen3Round2AuditionError(ValueError):
    """An isolated audition package is incomplete or cannot be trusted."""


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _metadata_revision(metadata_path: Path) -> tuple[str, str | None]:
    try:
        fields = metadata_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise Qwen3Round2AuditionError("model runtime metadata is unreadable") from exc
    if not fields or COMMIT_RE.fullmatch(fields[0]) is None:
        raise Qwen3Round2AuditionError("model runtime metadata revision is invalid")
    return fields[0], fields[1] if len(fields) > 1 and fields[1] else None


def _git_blob_sha1(path: Path) -> str:
    """Return Git's SHA-1 object id for one regular file without loading it all."""
    digest = hashlib.sha1()
    digest.update(f"blob {path.stat().st_size}\0".encode("ascii"))
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified_metadata_etag(path: Path, etag: str | None, sha256: str) -> tuple[str, str]:
    """Validate the Hugging Face cache's file-content ETag against local bytes."""
    if etag is None:
        raise Qwen3Round2AuditionError("model runtime metadata ETag is missing")
    if SHA256_RE.fullmatch(etag) is not None:
        algorithm, actual = "sha256", sha256
    elif COMMIT_RE.fullmatch(etag) is not None:
        algorithm, actual = "git_blob_sha1", _git_blob_sha1(path)
    else:
        raise Qwen3Round2AuditionError("model runtime metadata ETag is unsupported")
    if actual != etag:
        label = "SHA-256" if algorithm == "sha256" else "Git blob SHA-1"
        raise Qwen3Round2AuditionError(f"model runtime {label} ETag does not match file")
    return algorithm, actual


def _model_card_license(model_card: Path) -> str:
    try:
        payload = model_card.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise Qwen3Round2AuditionError("model card is unreadable") from exc
    match = re.match(r"---\s*\r?\n(?:.*\r?\n)*?license:\s*([^\s]+)", payload)
    if match is None:
        raise Qwen3Round2AuditionError("model card YAML license is missing")
    return match.group(1)


def build_model_runtime_receipt(
    model_root: str | Path, *, model_id: str, revision: str
) -> dict[str, object]:
    """Hash every local file required by the two supported Qwen3 runtime models."""
    if model_id not in {CUSTOM_VOICE_MODEL, VOICE_DESIGN_MODEL} or COMMIT_RE.fullmatch(revision) is None:
        raise Qwen3Round2AuditionError("model receipt identity or revision is invalid")
    root = Path(model_root)
    model_dir = root / model_id.removeprefix("Qwen/")
    try:
        if root.is_symlink() or not root.is_dir() or model_dir.is_symlink() or not model_dir.is_dir():
            raise Qwen3Round2AuditionError("model runtime directory is invalid")
        root = root.resolve(strict=True)
        model_dir = model_dir.resolve(strict=True)
        model_dir.relative_to(root)
    except OSError as exc:
        raise Qwen3Round2AuditionError("model runtime directory cannot be resolved") from exc
    runtime_files: list[dict[str, str]] = []
    for relative_name in MODEL_RUNTIME_FILES:
        path = _relative_child(model_dir, relative_name, "model runtime file")
        metadata = _relative_child(
            model_dir / ".cache" / "huggingface" / "download",
            f"{relative_name}.metadata",
            "model runtime metadata",
        )
        metadata_revision, metadata_etag = _metadata_revision(metadata)
        if metadata_revision != revision:
            raise Qwen3Round2AuditionError("model runtime metadata revision does not match receipt")
        file_sha256 = sha256_file(path)
        etag_algorithm, etag_actual = _verified_metadata_etag(
            path, metadata_etag, file_sha256
        )
        item = {
            "relative_path": relative_name,
            "sha256": file_sha256,
            "metadata_revision": metadata_revision,
            "metadata_etag": metadata_etag,
            "metadata_etag_algorithm": etag_algorithm,
            "metadata_etag_actual": etag_actual,
        }
        runtime_files.append(item)
    license_value = _model_card_license(model_dir / "README.md")
    if license_value != "apache-2.0":
        raise Qwen3Round2AuditionError("model card license is not Apache-2.0")
    return {
        "model_id": model_id,
        "local_directory": model_id.removeprefix("Qwen/"),
        "revision": revision,
        "model_card_file": "README.md",
        "model_card_license": license_value,
        "runtime_files": runtime_files,
    }


def validate_model_runtime_receipts(
    model_source: Mapping[str, object], *, model_root: str | Path = DEFAULT_MODEL_ROOT
) -> None:
    """Require manifest receipts to equal fresh hashes from the loaded local directories."""
    receipts = model_source.get("runtime_receipts")
    if not isinstance(receipts, Mapping) or set(receipts) != {"custom_voice", "voice_design"}:
        raise Qwen3Round2AuditionError("model runtime receipts are missing")
    expected = {
        "custom_voice": build_model_runtime_receipt(
            model_root,
            model_id=CUSTOM_VOICE_MODEL,
            revision=str(model_source.get("custom_voice_revision")),
        ),
        "voice_design": build_model_runtime_receipt(
            model_root,
            model_id=VOICE_DESIGN_MODEL,
            revision=str(model_source.get("voice_design_revision")),
        ),
    }
    if dict(receipts) != expected:
        raise Qwen3Round2AuditionError("model runtime receipt does not match local files")


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Qwen3Round2AuditionError(f"cannot read JSON: {path}") from exc
    if not isinstance(value, dict):
        raise Qwen3Round2AuditionError(f"JSON must be an object: {path}")
    return value


def _valid_hash(value: object) -> bool:
    return isinstance(value, str) and SHA256_RE.fullmatch(value) is not None


def _relative_child(root: Path, value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise Qwen3Round2AuditionError(f"{label} path is invalid")
    relative = Path(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise Qwen3Round2AuditionError(f"{label} path must be relative")
    candidate = root / relative
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise Qwen3Round2AuditionError(f"{label} path escapes package") from exc
    if not resolved.is_file() or resolved.is_symlink():
        raise Qwen3Round2AuditionError(f"{label} must be a regular file")
    return resolved


def protected_sample_binding(
    project_root: str | Path, *, authorized_voice_root: str | Path | None = None
) -> dict[str, str]:
    """Hash every immutable official-sample binding used by this audition."""
    root = Path(project_root)
    sample_dir = root / "09_泛健康日更" / "work" / "benchmark-replica-v1" / "sample-003-2p5d"
    review_manifest_path = sample_dir / "review-pack-manifest-v1.json"
    review_pack_path = sample_dir / "review-pack-v1.json"
    draft_path = sample_dir / "render" / "draft.mp4"
    provenance_path = sample_dir / "voice-provenance-v1.json"
    authorized_manifest_path = root / "09_泛健康日更" / "benchmark" / "authorized-voice-manifest-v1.json"
    review_manifest = _load_json(review_manifest_path)
    artifacts = review_manifest.get("artifacts")
    if review_manifest.get("schema") != "benchmark-2p5d-review-pack-manifest-v1" or not isinstance(artifacts, list):
        raise Qwen3Round2AuditionError("official review-pack manifest is invalid")
    for artifact in artifacts:
        if not isinstance(artifact, Mapping):
            raise Qwen3Round2AuditionError("official review-pack artifact is invalid")
        path = _relative_child(sample_dir, artifact.get("path"), "official artifact")
        expected = artifact.get("sha256")
        if not _valid_hash(expected) or sha256_file(path) != expected:
            raise Qwen3Round2AuditionError("official sample artifact hash changed")
    provenance = _load_json(provenance_path)
    authorized = _load_json(authorized_manifest_path)
    expected_take = (
        authorized.get("selection", {})
        if isinstance(authorized.get("selection"), dict)
        else {}
    )
    expected_take = (
        expected_take.get("direct_narration", {})
        if isinstance(expected_take.get("direct_narration"), dict)
        else {}
    )
    configured_voice_root = (
        DEFAULT_AUTHORIZED_VOICE_ROOT
        if authorized_voice_root is None
        else Path(authorized_voice_root)
    )
    try:
        if configured_voice_root.is_symlink() or not configured_voice_root.is_dir():
            raise Qwen3Round2AuditionError("authorized voice root must be a regular directory")
        configured_voice_root = configured_voice_root.resolve(strict=True)
    except OSError as exc:
        raise Qwen3Round2AuditionError("authorized voice root cannot be resolved") from exc
    if not isinstance(expected_take, Mapping):
        raise Qwen3Round2AuditionError("authorized direct narration receipt is invalid")
    try:
        direct_take_path = _relative_child(
            configured_voice_root, expected_take.get("relative_path"), "authorized take05-full"
        )
    except Qwen3Round2AuditionError as exc:
        raise Qwen3Round2AuditionError("actual take05-full is missing or unsafe") from exc
    actual_take_sha256 = sha256_file(direct_take_path)
    if (
        provenance.get("selected_take") != "take05-full"
        or provenance.get("source_filename") != expected_take.get("relative_path")
        or provenance.get("source_sha256") != expected_take.get("expected_sha256")
        or not _valid_hash(provenance.get("source_sha256"))
        or actual_take_sha256 != expected_take.get("expected_sha256")
    ):
        raise Qwen3Round2AuditionError("actual take05-full binding is invalid")
    return {
        "official_review_pack_manifest_sha256": sha256_file(review_manifest_path),
        "official_review_pack_sha256": sha256_file(review_pack_path),
        "official_draft_sha256": sha256_file(draft_path),
        "official_voice_provenance_sha256": sha256_file(provenance_path),
        "take05_full_sha256": actual_take_sha256,
        "authorized_voice_manifest_sha256": sha256_file(authorized_manifest_path),
    }


def _probe_audio(path: Path) -> dict[str, object]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration,bit_rate:stream=codec_type,codec_name,sample_rate,channels",
        "-of",
        "json",
        str(path),
    ]
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise Qwen3Round2AuditionError("ffprobe failed for audition candidate")
    try:
        payload = json.loads(completed.stdout)
        streams = payload["streams"]
        stream = next(item for item in streams if item.get("codec_type") == "audio")
        duration = float(payload["format"]["duration"])
        sample_rate = int(stream["sample_rate"])
        channels = int(stream["channels"])
        codec = str(stream["codec_name"])
        bit_rate = int(payload["format"].get("bit_rate", 0))
    except (KeyError, StopIteration, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise Qwen3Round2AuditionError("ffprobe returned invalid candidate metadata") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise Qwen3Round2AuditionError("candidate duration is invalid")
    return {
        "duration_seconds": round(duration, 6),
        "sample_rate": sample_rate,
        "channels": channels,
        "codec": codec,
        "bit_rate": bit_rate,
    }


def validate_audition_pack(
    package_root: str | Path,
    *,
    project_root: str | Path | None = None,
    model_root: str | Path = DEFAULT_MODEL_ROOT,
) -> dict[str, object]:
    """Validate a complete Qwen3 round-two package without model inference."""
    root = Path(package_root).resolve(strict=True)
    manifest = _load_json(root / "manifest-v1.json")
    if manifest.get("schema") != SCHEMA or manifest.get("status") != "ready_for_blind_listening":
        raise Qwen3Round2AuditionError("audition manifest schema or status is invalid")
    policy = manifest.get("policy")
    if (
        not isinstance(policy, Mapping)
        or set(policy) != POLICY_FALSE_FIELDS
        or any(policy.get(field) is not False for field in POLICY_FALSE_FIELDS)
    ):
        raise Qwen3Round2AuditionError("audition policy disclosure is invalid")
    disclosure = manifest.get("disclosure")
    if not isinstance(disclosure, Mapping) or disclosure.get("ai_generated_voice") is not True:
        raise Qwen3Round2AuditionError("AI voice disclosure is missing")
    source = manifest.get("source")
    expected_text_hash = sha256_text(AUDITION_TEXT)
    if (
        not isinstance(source, Mapping)
        or source.get("text") != AUDITION_TEXT
        or source.get("text_sha256") != expected_text_hash
    ):
        raise Qwen3Round2AuditionError("fixed audition text or its hash is invalid")
    model_source = manifest.get("model_source")
    if (
        not isinstance(model_source, Mapping)
        or model_source.get("license") != "Apache-2.0"
        or model_source.get("official_repository") != OFFICIAL_REPOSITORY
        or model_source.get("official_models") != OFFICIAL_MODELS
        or not isinstance(model_source.get("custom_voice_revision"), str)
        or COMMIT_RE.fullmatch(str(model_source.get("custom_voice_revision"))) is None
        or not isinstance(model_source.get("voice_design_revision"), str)
        or COMMIT_RE.fullmatch(str(model_source.get("voice_design_revision"))) is None
    ):
        raise Qwen3Round2AuditionError("official model revision or license is invalid")
    validate_model_runtime_receipts(model_source, model_root=model_root)
    candidates = manifest.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 3:
        raise Qwen3Round2AuditionError("exactly three audition candidates are required")
    expected_ids = {"candidate-a", "candidate-b", "candidate-c"}
    observed_ids: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise Qwen3Round2AuditionError("candidate entry is invalid")
        candidate_id = candidate.get("id")
        if not isinstance(candidate_id, str) or candidate_id in observed_ids:
            raise Qwen3Round2AuditionError("candidate id is invalid")
        observed_ids.add(candidate_id)
        if candidate_id in {"candidate-a", "candidate-b"}:
            expected_model = CUSTOM_VOICE_MODEL
            expected_method = "generate_custom_voice"
            revision_key = "custom_voice_revision"
        elif candidate_id == "candidate-c" and candidate.get("generation_method") == "generate_voice_design":
            expected_model = VOICE_DESIGN_MODEL
            expected_method = "generate_voice_design"
            revision_key = "voice_design_revision"
        elif candidate_id == "candidate-c" and candidate.get("generation_method") == "generate_custom_voice":
            expected_model = CUSTOM_VOICE_MODEL
            expected_method = "generate_custom_voice"
            revision_key = "custom_voice_revision"
        else:
            raise Qwen3Round2AuditionError("candidate provenance is invalid")
        if (
            candidate.get("engine") != "Qwen3TTSModel"
            or candidate.get("model") != expected_model
            or candidate.get("model_license") != "Apache-2.0"
            or candidate.get("generation_method") != expected_method
            or candidate.get("model_revision") != model_source.get(revision_key)
        ):
            raise Qwen3Round2AuditionError("candidate provenance is not bound to its official model")
        rendered = _relative_child(root, candidate.get("file"), "candidate")
        mp3 = _relative_child(root, candidate.get("mp3_file"), "candidate MP3")
        raw = _relative_child(root, candidate.get("raw_file"), "raw candidate")
        if rendered.parent != root or mp3.parent != root or raw.parent != root / "raw":
            raise Qwen3Round2AuditionError("candidate files are outside the isolated layout")
        if not _valid_hash(candidate.get("sha256")) or sha256_file(rendered) != candidate.get("sha256"):
            raise Qwen3Round2AuditionError("candidate rendered hash is invalid")
        if not _valid_hash(candidate.get("raw_sha256")) or sha256_file(raw) != candidate.get("raw_sha256"):
            raise Qwen3Round2AuditionError("candidate raw hash is invalid")
        if not _valid_hash(candidate.get("mp3_sha256")) or sha256_file(mp3) != candidate.get("mp3_sha256"):
            raise Qwen3Round2AuditionError("candidate MP3 hash is invalid")
        if candidate.get("text_sha256") != expected_text_hash:
            raise Qwen3Round2AuditionError("candidate audition text hash is invalid")
        media = candidate.get("media")
        if not isinstance(media, Mapping):
            raise Qwen3Round2AuditionError("candidate media receipt is invalid")
        inspected = _probe_audio(rendered)
        inspected_mp3 = _probe_audio(mp3)
        if (
            inspected["sample_rate"] != 48000
            or inspected["channels"] != 1
            or inspected["codec"] != "pcm_s24le"
            or media.get("sample_rate") != inspected["sample_rate"]
            or media.get("channels") != inspected["channels"]
            or media.get("codec") != inspected["codec"]
        ):
            raise Qwen3Round2AuditionError("candidate audio normalization is invalid")
        mp3_media = candidate.get("mp3_media")
        if (
            not isinstance(mp3_media, Mapping)
            or inspected_mp3["sample_rate"] != 48000
            or inspected_mp3["channels"] != 1
            or inspected_mp3["codec"] != "mp3"
            or int(inspected_mp3["bit_rate"]) < 160000
            or mp3_media.get("sample_rate") != inspected_mp3["sample_rate"]
            or mp3_media.get("channels") != inspected_mp3["channels"]
            or mp3_media.get("codec") != inspected_mp3["codec"]
            or not isinstance(mp3_media.get("bit_rate"), int)
            or int(mp3_media["bit_rate"]) < 160000
        ):
            raise Qwen3Round2AuditionError("candidate MP3 bitrate or media receipt is invalid")
    if observed_ids != expected_ids:
        raise Qwen3Round2AuditionError("candidate IDs do not support blind listening")
    candidate_c = next(candidate for candidate in candidates if candidate.get("id") == "candidate-c")
    design_attempt = manifest.get("voice_design_attempt")
    if not isinstance(design_attempt, Mapping):
        raise Qwen3Round2AuditionError("VoiceDesign attempt receipt is missing")
    design_status = design_attempt.get("status")
    if design_status == "succeeded":
        if (
            candidate_c.get("generation_method") != "generate_voice_design"
            or candidate_c.get("voice_design_is_original") is not True
            or candidate_c.get("voice_design_fallback") is not False
        ):
            raise Qwen3Round2AuditionError("successful VoiceDesign receipt does not match candidate C")
    elif design_status == "failed_and_fell_back":
        try:
            evidence = _relative_child(
                root, design_attempt.get("failure_evidence_file"), "VoiceDesign failure evidence"
            )
        except Qwen3Round2AuditionError as exc:
            raise Qwen3Round2AuditionError("VoiceDesign failure evidence is missing") from exc
        if (
            not _valid_hash(design_attempt.get("failure_evidence_sha256"))
            or sha256_file(evidence) != design_attempt.get("failure_evidence_sha256")
            or candidate_c.get("generation_method") != "generate_custom_voice"
            or candidate_c.get("voice_design_is_original") is not False
            or candidate_c.get("voice_design_fallback") is not True
        ):
            raise Qwen3Round2AuditionError("VoiceDesign failure evidence or fallback is invalid")
    else:
        raise Qwen3Round2AuditionError("VoiceDesign attempt status is invalid")
    bindings = manifest.get("protected_sample_bindings")
    if not isinstance(bindings, Mapping):
        raise Qwen3Round2AuditionError("protected sample binding receipt is missing")
    before = bindings.get("before")
    after = bindings.get("after")
    current = protected_sample_binding(
        Path(project_root) if project_root is not None else Path(__file__).resolve().parents[2]
    )
    if before != current or after != current:
        raise Qwen3Round2AuditionError("formal sample binding changed or receipt is stale")
    return {"candidate_count": len(candidates), "candidate_ids": sorted(observed_ids), "bindings": dict(bindings)}
