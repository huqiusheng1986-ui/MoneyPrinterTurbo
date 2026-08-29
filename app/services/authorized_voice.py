"""Local-only, hash-bound reference voice preflight and narration contracts.

This module deliberately does not load a speech model, upload audio, or read a
voice root implicitly.  A caller must supply the local reference root and may
only request the engine recorded in the approved manifest.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Mapping


VOICE_MANIFEST_SCHEMA = "authorized-local-voice-manifest-v1"
NARRATION_JOB_SCHEMA = "authorized-local-narration-job-v1"
OUTPUT_QA_SCHEMA = "authorized-local-voice-output-qa-v1"
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_BACKUP_REASONS = frozenset(
    {"line-specific pronunciation failure", "line-specific prosody failure"}
)
_MANIFEST_FIELDS = frozenset(
    {
        "schema",
        "rights_and_consent",
        "selection",
        "engine_policy",
        "audio_defaults",
    }
)


class VoiceAssetError(ValueError):
    """The proposed local voice use is not safely authorized or inspectable."""


@dataclass(frozen=True, slots=True)
class AudioInspection:
    container: str
    codec: str
    duration_seconds: float
    sample_rate: int
    channels: int


@dataclass(frozen=True, slots=True)
class ValidatedVoiceManifest:
    """One validated, in-memory manifest snapshot for a single authorization flow."""

    path: Path
    manifest: dict[str, Any]
    frozen_bytes: bytes
    sha256: str


@dataclass(frozen=True, slots=True)
class ReferencePreflight:
    reference_id: str
    path: Path
    sha256: str
    voice_manifest_sha256: str
    inspection: AudioInspection
    backup_reason: str | None


@dataclass(frozen=True, slots=True)
class NarrationJob:
    schema: str
    status: str
    blocked: bool
    todo: str | None
    job_sha256: str
    script_sha256: str
    voice_manifest_sha256: str
    engine: str
    reference_id: str
    reference_sha256: str
    backup_reason: str | None
    authorization_basis: str


Probe = Callable[[Path], Mapping[str, Any]]


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _read_manifest_bytes(path: str | Path) -> tuple[Path, bytes]:
    manifest_path = Path(path)
    try:
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise VoiceAssetError("voice manifest must be a regular file")
        return manifest_path, manifest_path.read_bytes()
    except OSError as exc:
        raise VoiceAssetError("cannot read voice manifest") from exc


def _decode_manifest(payload: bytes) -> dict[str, Any]:
    try:
        decoded = json.loads(
            payload.decode("utf-8", errors="strict"), object_pairs_hook=_unique_object
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise VoiceAssetError("voice manifest JSON is invalid") from exc
    if not isinstance(decoded, dict):
        raise VoiceAssetError("voice manifest must be a JSON object")
    return decoded


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _require_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VoiceAssetError(f"voice manifest {label} is invalid")
    return value


def _require_exact_keys(
    value: object, keys: frozenset[str], label: str
) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise VoiceAssetError(f"voice manifest {label} fields are invalid")
    return value


def _validate_relative_path(value: object, label: str) -> str:
    path = _require_string(value, label)
    candidate = Path(path)
    if candidate.is_absolute() or any(
        part in {"", ".", ".."} for part in candidate.parts
    ):
        raise VoiceAssetError(f"voice manifest {label} must be a safe relative path")
    return path


def _validate_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    if (
        set(manifest) != _MANIFEST_FIELDS
        or manifest.get("schema") != VOICE_MANIFEST_SCHEMA
    ):
        raise VoiceAssetError("voice manifest schema or fields are invalid")

    rights = _require_exact_keys(
        manifest["rights_and_consent"],
        frozenset(
            {
                "authorization_basis",
                "selection_status",
                "selected_on",
                "local_only",
                "cloud_upload_allowed",
            }
        ),
        "rights_and_consent",
    )
    if (
        rights["authorization_basis"]
        != "user-provided recordings for this project's local voice cloning test"
        or rights["selection_status"] != "approved_by_user"
        or rights["selected_on"] != "2026-08-22"
        or rights["local_only"] is not True
        or rights["cloud_upload_allowed"] is not False
    ):
        raise VoiceAssetError("voice manifest consent boundary is invalid")

    selection = _require_exact_keys(
        manifest["selection"],
        frozenset(
            {
                "engine",
                "reference_transcript",
                "primary",
                "direct_narration",
                "canonical_audition_sha256",
                "backup",
            }
        ),
        "selection",
    )
    if selection["engine"] != "IndexTTS-2.5":
        raise VoiceAssetError("voice manifest selected engine is invalid")
    if (
        selection["reference_transcript"]
        != "连续观察几天，看看睡眠、吃饭和活动有没有变化。"
    ):
        raise VoiceAssetError("voice manifest reference transcript is invalid")
    if not _is_sha256(selection["canonical_audition_sha256"]):
        raise VoiceAssetError("voice manifest canonical audition hash is invalid")
    primary = _require_exact_keys(
        selection["primary"],
        frozenset({"id", "relative_path", "expected_sha256"}),
        "selection.primary",
    )
    if primary["id"] != "take05" or not _is_sha256(primary["expected_sha256"]):
        raise VoiceAssetError("voice manifest primary reference is invalid")
    _validate_relative_path(primary["relative_path"], "selection.primary.relative_path")
    direct_narration = _require_exact_keys(
        selection["direct_narration"],
        frozenset({"id", "relative_path", "expected_sha256"}),
        "selection.direct_narration",
    )
    if direct_narration["id"] != "take05-full" or not _is_sha256(
        direct_narration["expected_sha256"]
    ):
        raise VoiceAssetError("voice manifest direct narration is invalid")
    _validate_relative_path(
        direct_narration["relative_path"],
        "selection.direct_narration.relative_path",
    )
    backup = _require_exact_keys(
        selection["backup"],
        frozenset({"id", "relative_path", "expected_sha256", "allowed_only_for"}),
        "selection.backup",
    )
    if backup["id"] != "take04" or (
        backup["expected_sha256"] is not None
        and not _is_sha256(backup["expected_sha256"])
    ):
        raise VoiceAssetError("voice manifest backup reference is invalid")
    _validate_relative_path(backup["relative_path"], "selection.backup.relative_path")
    if (
        not isinstance(backup["allowed_only_for"], list)
        or set(backup["allowed_only_for"]) != _BACKUP_REASONS
    ):
        raise VoiceAssetError("voice manifest backup policy is invalid")

    engine_policy = _require_exact_keys(
        manifest["engine_policy"], frozenset({"allow", "deny"}), "engine_policy"
    )
    if engine_policy["allow"] != ["IndexTTS-2.5"] or engine_policy["deny"] != [
        "GPT-SoVITS-v2ProPlus"
    ]:
        raise VoiceAssetError("voice manifest engine policy is invalid")
    defaults = _require_exact_keys(
        manifest["audio_defaults"],
        frozenset(
            {
                "sample_rate",
                "channels",
                "target_integrated_loudness_lufs",
                "target_true_peak_dbtp",
                "duration_factor",
            }
        ),
        "audio_defaults",
    )
    if defaults != {
        "sample_rate": 48000,
        "channels": 1,
        "target_integrated_loudness_lufs": -19.0,
        "target_true_peak_dbtp": -2.0,
        "duration_factor": 1.0,
    }:
        raise VoiceAssetError("voice manifest audio defaults are invalid")
    return manifest


def load_voice_manifest(path: str | Path) -> dict[str, Any]:
    """Load the closed v1 manifest without accessing any reference audio."""
    return read_validated_voice_manifest(path).manifest


def read_validated_voice_manifest(path: str | Path) -> ValidatedVoiceManifest:
    """Read, validate, and hash one frozen manifest byte buffer exactly once."""
    manifest_path, payload = _read_manifest_bytes(path)
    manifest = _validate_manifest(_decode_manifest(payload))
    return ValidatedVoiceManifest(
        path=manifest_path,
        manifest=manifest,
        frozen_bytes=payload,
        sha256=hashlib.sha256(payload).hexdigest(),
    )


def voice_manifest_sha256(path: str | Path) -> str:
    """Hash the exact authorized manifest bytes used to plan a narration job."""
    return read_validated_voice_manifest(path).sha256


def _configured_root(
    reference_root: str | Path, project_root: str | Path | None
) -> Path:
    root = Path(reference_root)
    if not root.is_absolute():
        if project_root is None:
            raise VoiceAssetError(
                "relative reference root requires an explicit project root"
            )
        root = Path(project_root) / root
    try:
        if root.is_symlink() or not root.is_dir():
            raise VoiceAssetError(
                "configured reference root must be a regular directory"
            )
        return root.resolve(strict=True)
    except OSError as exc:
        raise VoiceAssetError("cannot resolve configured reference root") from exc


def _plain_child(root: Path, relative_path: str) -> Path:
    candidate = root / relative_path
    current = root
    try:
        for part in Path(relative_path).parts:
            current = current / part
            if current.is_symlink():
                raise VoiceAssetError("reference path contains a symlink")
        if not candidate.is_file():
            raise VoiceAssetError("reference file is missing or not a regular file")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        return resolved
    except VoiceAssetError:
        raise
    except (OSError, ValueError) as exc:
        raise VoiceAssetError("reference path escapes configured root") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise VoiceAssetError("cannot hash reference file") from exc
    return digest.hexdigest()


def _ffprobe(path: Path) -> Mapping[str, Any]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=format_name,duration:stream=codec_type,codec_name,sample_rate,channels",
        "-of",
        "json",
        os.fspath(path),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise VoiceAssetError(
            "local ffprobe is unavailable; manual preflight is required"
        ) from exc
    if completed.returncode != 0:
        raise VoiceAssetError("ffprobe could not inspect reference WAV")
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise VoiceAssetError("ffprobe returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise VoiceAssetError("ffprobe returned an invalid inspection")
    return payload


def _inspect_wav(path: Path, probe: Probe | None) -> AudioInspection:
    try:
        payload = (probe or _ffprobe)(path)
        format_info = payload["format"]
        streams = payload["streams"]
        if not isinstance(format_info, Mapping) or not isinstance(streams, list):
            raise ValueError("shape")
        format_names = str(format_info["format_name"]).split(",")
        audio_streams = [
            stream for stream in streams if stream.get("codec_type") == "audio"
        ]
        if len(audio_streams) != 1 or "wav" not in format_names:
            raise ValueError("not wav")
        stream = audio_streams[0]
        codec = stream["codec_name"]
        sample_rate = int(stream["sample_rate"])
        channels = stream["channels"]
        duration = float(format_info["duration"])
        if (
            not isinstance(codec, str)
            or not codec.startswith("pcm_")
            or isinstance(channels, bool)
            or not isinstance(channels, int)
            or sample_rate <= 0
            or channels <= 0
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ValueError("audio values")
        return AudioInspection("wav", codec, duration, sample_rate, channels)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise VoiceAssetError("reference must be an inspectable PCM WAV") from exc


def preflight_reference(
    manifest_path: str | Path,
    *,
    reference_root: str | Path,
    reference_id: str = "take05",
    backup_reason: str | None = None,
    probe: Probe | None = None,
    project_root: str | Path | None = None,
) -> ReferencePreflight:
    """Resolve and inspect one hash-bound local reference without uploading it."""
    validated_manifest = read_validated_voice_manifest(manifest_path)
    return _preflight_validated_reference(
        validated_manifest,
        reference_root=reference_root,
        reference_id=reference_id,
        backup_reason=backup_reason,
        probe=probe,
        project_root=project_root,
    )


def preflight_direct_narration(
    manifest_path: str | Path,
    *,
    narration_path: str | Path,
    probe: Probe | None = None,
    project_root: str | Path | None = None,
) -> ReferencePreflight:
    """Authorize the exact full take used directly in a sample render.

    The supplied file must be the manifest's ``direct_narration`` child of its
    containing directory.  It is inspected and hash-bound without upload or
    voice generation.
    """
    validated_manifest = read_validated_voice_manifest(manifest_path)
    supplied = Path(narration_path)
    if not supplied.is_absolute():
        if project_root is None:
            raise VoiceAssetError(
                "relative direct narration path requires an explicit project root"
            )
        supplied = Path(project_root) / supplied
    if supplied.is_symlink():
        raise VoiceAssetError("direct narration path contains a symlink")
    root = _configured_root(supplied.parent, None)
    selected = validated_manifest.manifest["selection"]["direct_narration"]
    authorized_path = _plain_child(root, selected["relative_path"])
    try:
        if supplied.resolve(strict=True) != authorized_path:
            raise VoiceAssetError(
                "direct narration path does not match the authorized manifest"
            )
    except OSError as exc:
        raise VoiceAssetError("direct narration file cannot be resolved") from exc
    actual_sha256 = _sha256_file(authorized_path)
    if actual_sha256 != selected["expected_sha256"]:
        raise VoiceAssetError(
            "direct narration SHA-256 does not match the authorized manifest"
        )
    return ReferencePreflight(
        reference_id=selected["id"],
        path=authorized_path,
        sha256=actual_sha256,
        voice_manifest_sha256=validated_manifest.sha256,
        inspection=_inspect_wav(authorized_path, probe),
        backup_reason=None,
    )


def _preflight_validated_reference(
    validated_manifest: ValidatedVoiceManifest,
    *,
    reference_root: str | Path,
    reference_id: str,
    backup_reason: str | None,
    probe: Probe | None,
    project_root: str | Path | None,
) -> ReferencePreflight:
    """Preflight only against an already frozen, validated manifest snapshot."""
    manifest = validated_manifest.manifest
    if reference_id == "take05":
        if backup_reason is not None:
            raise VoiceAssetError("primary reference must not include a backup reason")
        selected = manifest["selection"]["primary"]
    elif reference_id == "take04":
        selected = manifest["selection"]["backup"]
        if backup_reason not in _BACKUP_REASONS:
            raise VoiceAssetError(
                "backup reference requires a recorded pronunciation or prosody failure"
            )
        if selected["expected_sha256"] is None:
            raise VoiceAssetError(
                "backup reference is blocked until its expected SHA-256 is recorded"
            )
    else:
        raise VoiceAssetError("reference is not authorized by this manifest")
    root = _configured_root(reference_root, project_root)
    path = _plain_child(root, selected["relative_path"])
    actual_sha256 = _sha256_file(path)
    if actual_sha256 != selected["expected_sha256"]:
        raise VoiceAssetError(
            "reference SHA-256 does not match the authorized manifest"
        )
    return ReferencePreflight(
        reference_id=reference_id,
        path=path,
        sha256=actual_sha256,
        voice_manifest_sha256=validated_manifest.sha256,
        inspection=_inspect_wav(path, probe),
        backup_reason=backup_reason,
    )


def _script_sha256(script: str | bytes) -> str:
    if isinstance(script, str):
        payload = script.encode("utf-8")
    elif isinstance(script, bytes):
        payload = script
    else:
        raise VoiceAssetError("narration script must be text or bytes")
    if not payload:
        raise VoiceAssetError("narration script must not be empty")
    return hashlib.sha256(payload).hexdigest()


def build_narration_job(
    manifest_path: str | Path,
    *,
    script: str | bytes,
    reference_root: str | Path,
    engine: str | None = None,
    reference_id: str = "take05",
    backup_reason: str | None = None,
    runtime_available: bool = False,
    probe: Probe | None = None,
    project_root: str | Path | None = None,
) -> NarrationJob:
    """Create a non-generating local narration contract, never a voice fallback."""
    validated_manifest = read_validated_voice_manifest(manifest_path)
    manifest = validated_manifest.manifest
    selected_engine = manifest["selection"]["engine"]
    requested_engine = selected_engine if engine is None else engine
    if (
        requested_engine != selected_engine
        or requested_engine not in manifest["engine_policy"]["allow"]
        or requested_engine in manifest["engine_policy"]["deny"]
    ):
        raise VoiceAssetError(
            "requested engine is denied or not the selected IndexTTS engine"
        )
    if not isinstance(runtime_available, bool):
        raise VoiceAssetError("runtime availability must be explicit")
    if runtime_available:
        raise VoiceAssetError(
            "a safely callable local IndexTTS adapter is not implemented; manual use is required"
        )
    reference = _preflight_validated_reference(
        validated_manifest,
        reference_root=reference_root,
        reference_id=reference_id,
        backup_reason=backup_reason,
        probe=probe,
        project_root=project_root,
    )
    script_hash = _script_sha256(script)
    manifest_hash = validated_manifest.sha256
    job_binding = {
        "schema": NARRATION_JOB_SCHEMA,
        "script_sha256": script_hash,
        "voice_manifest_sha256": manifest_hash,
        "engine": requested_engine,
        "reference_id": reference.reference_id,
        "reference_sha256": reference.sha256,
        "backup_reason": reference.backup_reason,
    }
    job_hash = hashlib.sha256(
        json.dumps(
            job_binding, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    unavailable_todo = "TODO: configure an approved local IndexTTS-2.5 runtime; do not substitute another voice."
    return NarrationJob(
        schema=NARRATION_JOB_SCHEMA,
        status="manual_required",
        blocked=True,
        todo=unavailable_todo,
        job_sha256=job_hash,
        script_sha256=script_hash,
        voice_manifest_sha256=manifest_hash,
        engine=requested_engine,
        reference_id=reference.reference_id,
        reference_sha256=reference.sha256,
        backup_reason=reference.backup_reason,
        authorization_basis=manifest["rights_and_consent"]["authorization_basis"],
    )


def validate_output_qa(
    job: NarrationJob, metadata: Mapping[str, Any]
) -> dict[str, Any]:
    """Return a source-bound QA receipt after validating production audio targets.

    The caller supplies locally measured metadata.  This function intentionally
    does not open, upload, or generate audio.
    """
    required = {
        "duration_seconds",
        "sample_rate",
        "channels",
        "integrated_loudness_lufs",
        "true_peak_dbtp",
        "duration_factor",
    }
    if set(metadata) != required:
        raise VoiceAssetError("output QA metadata fields are invalid")
    duration = metadata["duration_seconds"]
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(float(duration))
        or duration <= 0
    ):
        raise VoiceAssetError("output QA duration_seconds is invalid")
    expected = {
        "sample_rate": 48000,
        "channels": 1,
        "integrated_loudness_lufs": -19.0,
        "true_peak_dbtp": -2.0,
        "duration_factor": 1.0,
    }
    for key, value in expected.items():
        if metadata[key] != value:
            raise VoiceAssetError(
                f"output QA {key} does not match the authorized target"
            )
    return {
        "schema": OUTPUT_QA_SCHEMA,
        "status": "qa_metadata_verified",
        "narration_job_sha256": job.job_sha256,
        "script_sha256": job.script_sha256,
        "voice_manifest_sha256": job.voice_manifest_sha256,
        "engine": job.engine,
        "source": {
            "reference_id": job.reference_id,
            "reference_sha256": job.reference_sha256,
            "backup_reason": job.backup_reason,
            "authorization_basis": job.authorization_basis,
        },
        "audio": {
            "duration_seconds": float(duration),
            **expected,
        },
    }
