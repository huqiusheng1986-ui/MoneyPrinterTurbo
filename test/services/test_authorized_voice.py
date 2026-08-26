from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import wave

import pytest

from app.services import authorized_voice as voice_service
from app.services.authorized_voice import (
    VoiceAssetError,
    build_narration_job,
    load_voice_manifest,
    preflight_direct_narration,
    preflight_reference,
    validate_output_qa,
)


def _write_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(b"\x00\x00" * 4800)


def _manifest_for(root: Path, *, backup_hash: str | None = None) -> Path:
    selected = root / "take05-selected.wav"
    direct = root / "take05-full.wav"
    backup = root / "take04.wav"
    _write_wav(selected)
    _write_wav(direct)
    _write_wav(backup)
    payload = {
        "schema": "authorized-local-voice-manifest-v1",
        "rights_and_consent": {
            "authorization_basis": "user-provided recordings for this project's local voice cloning test",
            "selection_status": "approved_by_user",
            "selected_on": "2026-08-22",
            "local_only": True,
            "cloud_upload_allowed": False,
        },
        "selection": {
            "engine": "IndexTTS-2.5",
            "reference_transcript": "连续观察几天，看看睡眠、吃饭和活动有没有变化。",
            "primary": {
                "id": "take05",
                "relative_path": "take05-selected.wav",
                "expected_sha256": hashlib.sha256(selected.read_bytes()).hexdigest(),
            },
            "direct_narration": {
                "id": "take05-full",
                "relative_path": "take05-full.wav",
                "expected_sha256": hashlib.sha256(direct.read_bytes()).hexdigest(),
            },
            "canonical_audition_sha256": "01ea14f35cbf7a55e48fc9c8ab9e5dd22fb6939d1adbac0f0f3d6b559f5cf759",
            "backup": {
                "id": "take04",
                "relative_path": "take04.wav",
                "expected_sha256": backup_hash,
                "allowed_only_for": [
                    "line-specific pronunciation failure",
                    "line-specific prosody failure",
                ],
            },
        },
        "engine_policy": {
            "allow": ["IndexTTS-2.5"],
            "deny": ["GPT-SoVITS-v2ProPlus"],
        },
        "audio_defaults": {
            "sample_rate": 48000,
            "channels": 1,
            "target_integrated_loudness_lufs": -19.0,
            "target_true_peak_dbtp": -2.0,
            "duration_factor": 1.0,
        },
    }
    path = root / "manifest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _probe(_: Path) -> dict[str, object]:
    return {
        "format": {"format_name": "wav", "duration": "0.1"},
        "streams": [
            {
                "codec_type": "audio",
                "codec_name": "pcm_s16le",
                "sample_rate": "48000",
                "channels": 1,
            }
        ],
    }


def test_preflight_binds_selected_local_wav_to_manifest_hash(tmp_path: Path) -> None:
    """Removing hash/type validation could let a different local recording be cloned."""
    manifest_path = _manifest_for(tmp_path)

    result = preflight_reference(manifest_path, reference_root=tmp_path, probe=_probe)

    assert result.reference_id == "take05"
    assert (
        result.sha256
        == hashlib.sha256((tmp_path / "take05-selected.wav").read_bytes()).hexdigest()
    )
    assert result.inspection.sample_rate == 48000
    assert result.inspection.channels == 1
    assert result.inspection.codec == "pcm_s16le"


def test_direct_narration_preflight_binds_file_and_frozen_manifest(
    tmp_path: Path,
) -> None:
    """The finished sample must not self-assert authorization outside the voice manifest."""
    manifest_path = _manifest_for(tmp_path)
    expected_manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    result = preflight_direct_narration(
        manifest_path,
        narration_path=tmp_path / "take05-full.wav",
        probe=_probe,
    )

    assert result.reference_id == "take05-full"
    assert result.voice_manifest_sha256 == expected_manifest_hash
    assert (
        result.sha256
        == hashlib.sha256((tmp_path / "take05-full.wav").read_bytes()).hexdigest()
    )

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["selection"]["direct_narration"]["expected_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(VoiceAssetError, match="SHA-256"):
        preflight_direct_narration(
            manifest_path,
            narration_path=tmp_path / "take05-full.wav",
            probe=_probe,
        )


@pytest.mark.parametrize(
    "relative_path", ("../take05-selected.wav", "nested/../../take05-selected.wav")
)
def test_preflight_rejects_reference_path_traversal(
    tmp_path: Path, relative_path: str
) -> None:
    """Removing root containment would expose arbitrary files to a cloning runtime."""
    manifest_path = _manifest_for(tmp_path)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["selection"]["primary"]["relative_path"] = relative_path
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(VoiceAssetError, match="relative"):
        preflight_reference(manifest_path, reference_root=tmp_path, probe=_probe)


def test_preflight_rejects_tampered_bytes_and_non_wav_probe(tmp_path: Path) -> None:
    """Skipping either byte binding or PCM-WAV inspection could clone an unauthorized type."""
    manifest_path = _manifest_for(tmp_path)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["selection"]["primary"]["expected_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(VoiceAssetError, match="SHA-256"):
        preflight_reference(manifest_path, reference_root=tmp_path, probe=_probe)

    payload["selection"]["primary"]["expected_sha256"] = hashlib.sha256(
        (tmp_path / "take05-selected.wav").read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(VoiceAssetError, match="PCM WAV"):
        preflight_reference(
            manifest_path,
            reference_root=tmp_path,
            probe=lambda _: {
                "format": {"format_name": "mp3", "duration": "0.1"},
                "streams": [
                    {
                        "codec_type": "audio",
                        "codec_name": "mp3",
                        "sample_rate": "48000",
                        "channels": 1,
                    }
                ],
            },
        )


def test_narration_job_never_substitutes_when_approved_runtime_is_unavailable(
    tmp_path: Path,
) -> None:
    """Replacing a missing IndexTTS runtime with another voice must remain impossible."""
    manifest_path = _manifest_for(tmp_path)

    job = build_narration_job(
        manifest_path,
        script="连续观察记录。",
        reference_root=tmp_path,
        runtime_available=False,
        probe=_probe,
    )

    assert job.status == "manual_required"
    assert job.blocked is True
    assert job.engine == "IndexTTS-2.5"
    assert (
        job.script_sha256
        == hashlib.sha256("连续观察记录。".encode("utf-8")).hexdigest()
    )
    assert len(job.voice_manifest_sha256) == 64
    assert "do not substitute" in job.todo


def test_narration_job_uses_one_frozen_manifest_read_when_file_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later manifest replacement must not change the policy bytes bound to a job."""
    manifest_path = _manifest_for(tmp_path)
    manifest_a = manifest_path.read_bytes()
    replacement = json.loads(manifest_a.decode("utf-8"))
    replacement["selection"]["backup"]["expected_sha256"] = hashlib.sha256(
        (tmp_path / "take04.wav").read_bytes()
    ).hexdigest()
    manifest_b = json.dumps(replacement, ensure_ascii=False).encode("utf-8")
    reads = 0
    original_reader = voice_service._read_manifest_bytes

    def replace_after_first_read(path: str | Path) -> tuple[Path, bytes]:
        nonlocal reads
        result = original_reader(path)
        reads += 1
        if reads == 1:
            manifest_path.write_bytes(manifest_b)
        return result

    monkeypatch.setattr(voice_service, "_read_manifest_bytes", replace_after_first_read)

    job = build_narration_job(
        manifest_path,
        script="冻结清单绑定。",
        reference_root=tmp_path,
        probe=_probe,
    )

    assert reads == 1
    assert job.voice_manifest_sha256 == hashlib.sha256(manifest_a).hexdigest()
    assert job.voice_manifest_sha256 != hashlib.sha256(manifest_b).hexdigest()


def test_narration_job_rejects_the_explicitly_denied_engine(tmp_path: Path) -> None:
    """Changing the requested engine must not bypass the manifest's GPT-SoVITS denial."""
    manifest_path = _manifest_for(tmp_path)

    with pytest.raises(VoiceAssetError, match="denied"):
        build_narration_job(
            manifest_path,
            script="不得切换引擎。",
            reference_root=tmp_path,
            engine="GPT-SoVITS-v2ProPlus",
            probe=_probe,
        )


def test_runtime_availability_flag_cannot_claim_an_unimplemented_indextts_adapter(
    tmp_path: Path,
) -> None:
    """A caller-provided boolean must not turn an absent local runtime into ready status."""
    manifest_path = _manifest_for(tmp_path)

    with pytest.raises(VoiceAssetError, match="not implemented"):
        build_narration_job(
            manifest_path,
            script="不能伪造运行时。",
            reference_root=tmp_path,
            runtime_available=True,
            probe=_probe,
        )


def test_backup_requires_a_recorded_pronunciation_or_prosody_reason_and_hash(
    tmp_path: Path,
) -> None:
    """A generic fallback reason or unhashed take04 must never authorize fallback audio."""
    manifest_path = _manifest_for(tmp_path)
    with pytest.raises(VoiceAssetError, match="backup"):
        preflight_reference(
            manifest_path,
            reference_root=tmp_path,
            reference_id="take04",
            backup_reason="quality issue",
            probe=_probe,
        )

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["selection"]["backup"]["expected_sha256"] = hashlib.sha256(
        (tmp_path / "take04.wav").read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    result = preflight_reference(
        manifest_path,
        reference_root=tmp_path,
        reference_id="take04",
        backup_reason="line-specific prosody failure",
        probe=_probe,
    )

    assert result.reference_id == "take04"
    assert result.backup_reason == "line-specific prosody failure"


def test_output_qa_requires_default_audio_targets_and_job_provenance(
    tmp_path: Path,
) -> None:
    """A QA receipt with another script, sample rate, or source hash must not verify."""
    manifest_path = _manifest_for(tmp_path)
    job = build_narration_job(
        manifest_path,
        script="脚本绑定。",
        reference_root=tmp_path,
        runtime_available=False,
        probe=_probe,
    )
    metadata = {
        "duration_seconds": 2.5,
        "sample_rate": 48000,
        "channels": 1,
        "integrated_loudness_lufs": -19.0,
        "true_peak_dbtp": -2.0,
        "duration_factor": 1.0,
    }

    qa = validate_output_qa(job, metadata)

    assert qa["schema"] == "authorized-local-voice-output-qa-v1"
    assert qa["script_sha256"] == job.script_sha256
    assert qa["source"]["reference_id"] == "take05"
    metadata["sample_rate"] = 44100
    with pytest.raises(VoiceAssetError, match="sample_rate"):
        validate_output_qa(job, metadata)


def test_project_manifest_records_only_authorized_facts_and_no_reference_path() -> None:
    """A manifest that drifts from user authorization or stores an external path is unsafe."""
    manifest_path = (
        Path(__file__).resolve().parents[2]
        / "09_泛健康日更"
        / "benchmark"
        / "authorized-voice-manifest-v1.json"
    )

    manifest = load_voice_manifest(manifest_path)

    assert manifest["rights_and_consent"]["selection_status"] == "approved_by_user"
    assert manifest["selection"]["primary"]["expected_sha256"] == (
        "f17f95621e63b29b677fe421b02bdfbe0cde9c1ab63b713c710e43443024bc93"
    )
    assert manifest["selection"]["direct_narration"] == {
        "id": "take05-full",
        "relative_path": "take05-full.wav",
        "expected_sha256": (
            "81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1"
        ),
    }
    assert manifest["engine_policy"]["deny"] == ["GPT-SoVITS-v2ProPlus"]
    assert "wechat" not in manifest_path.read_text(encoding="utf-8").lower()


def test_preflight_cli_returns_a_blocked_manual_job_without_uploading_audio(
    tmp_path: Path,
) -> None:
    """Removing the local preflight would make a missing runtime look like a generated voice."""
    manifest_path = _manifest_for(tmp_path)
    script_path = tmp_path / "narration.txt"
    script_path.write_text("本地脚本。", encoding="utf-8")
    command = [
        sys.executable,
        str(
            Path(__file__).resolve().parents[2]
            / "09_泛健康日更"
            / "scripts"
            / "voice_preflight.py"
        ),
        "--manifest",
        str(manifest_path),
        "--reference-root",
        str(tmp_path),
        "--script-file",
        str(script_path),
    ]

    completed = subprocess.run(command, capture_output=True, text=True, check=False)

    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout)
    assert response["status"] == "manual_required"
    assert response["blocked"] is True
    assert response["reference_id"] == "take05"
    assert "narration_base64" not in completed.stdout
