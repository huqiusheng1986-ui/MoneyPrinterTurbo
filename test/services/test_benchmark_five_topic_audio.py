from __future__ import annotations

from pathlib import Path
import json
import shutil
import sys

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = PROJECT_ROOT / "09_泛健康日更" / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

import render_benchmark_five_topic_audio as batch_audio


PRODUCTION_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-007-five-topic-production-v01"
)


def test_invalid_staging_voice_pack_is_never_promoted(tmp_path: Path) -> None:
    staging = tmp_path / ".voice-v01.staging-test"
    destination = tmp_path / "voice-v01"
    staging.mkdir()
    (staging / "raw.wav").write_bytes(b"invalid")

    def reject_invalid_pack(candidate: Path) -> None:
        assert candidate == staging
        raise batch_audio.FiveTopicAudioError("配音时长或响度不合格")

    with pytest.raises(batch_audio.FiveTopicAudioError, match="时长或响度"):
        batch_audio.promote_validated_voice_pack(
            staging=staging,
            destination=destination,
            validate_staging=reject_invalid_pack,
        )

    assert staging.is_dir()
    assert not destination.exists()


@pytest.mark.parametrize(
    ("duration", "expected_padding"),
    ((28.56, 1.54), (29.68, 0.42), (30.0, 0.1), (30.1, 0.0), (32.64, 0.0)),
)
def test_short_voice_gets_only_end_padding_not_time_stretching(
    duration: float, expected_padding: float
) -> None:
    assert batch_audio.minimum_end_padding_seconds(duration) == expected_padding


def test_real_voice_validator_rejects_a_network_transfer_claim(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    temporary_production = tmp_path / "production"
    voice_root = temporary_production / "topics" / content_id / "voice-v01"
    voice_root.parent.mkdir(parents=True)
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    shutil.copy2(
        PRODUCTION_ROOT / batch_audio.MODEL_RECEIPT_NAME,
        temporary_production / batch_audio.MODEL_RECEIPT_NAME,
    )
    receipt_path = voice_root / "voice-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["network_audio_transfer"] = True
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    script = (voice_root / "script-v1.txt").read_text(encoding="utf-8").strip()
    monkeypatch.setattr(batch_audio, "PRODUCTION_ROOT", temporary_production)
    monkeypatch.setattr(
        batch_audio,
        "approved_topic_inputs",
        lambda **_: {
            "script": script,
            "script_sha256": receipt["script_sha256"],
            "approval_receipt_sha256": receipt["approval_receipt_sha256"],
        },
    )

    with pytest.raises(batch_audio.FiveTopicAudioError, match="回执绑定"):
        batch_audio.validate_voice_pack(content_id)


def test_audio_verify_only_does_not_create_a_missing_model_receipt(
    tmp_path: Path, monkeypatch
) -> None:
    production = tmp_path / "production"
    production.mkdir()
    monkeypatch.setattr(batch_audio, "PRODUCTION_ROOT", production)
    monkeypatch.setattr(batch_audio, "validate_production_batch", lambda **_: {})
    monkeypatch.setattr(batch_audio, "_selection_provenance", lambda: {"model": "bound"})

    with pytest.raises(batch_audio.FiveTopicAudioError, match="缺少声音模型"):
        batch_audio.generate_all_audio(verify_only=True)

    assert not (production / batch_audio.MODEL_RECEIPT_NAME).exists()


def test_real_voice_validator_remeasures_loudness_instead_of_trusting_receipt(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    temporary_production = tmp_path / "production"
    voice_root = temporary_production / "topics" / content_id / "voice-v01"
    voice_root.parent.mkdir(parents=True)
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    shutil.copy2(
        PRODUCTION_ROOT / batch_audio.MODEL_RECEIPT_NAME,
        temporary_production / batch_audio.MODEL_RECEIPT_NAME,
    )
    receipt_path = voice_root / "voice-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["audio"]["normalization"]["measured_integrated_loudness_lufs"] = -19.0
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    script = (voice_root / "script-v1.txt").read_text(encoding="utf-8").strip()
    monkeypatch.setattr(batch_audio, "PRODUCTION_ROOT", temporary_production)
    monkeypatch.setattr(
        batch_audio,
        "approved_topic_inputs",
        lambda **_: {
            "script": script,
            "script_sha256": receipt["script_sha256"],
            "approval_receipt_sha256": receipt["approval_receipt_sha256"],
        },
    )

    with pytest.raises(batch_audio.FiveTopicAudioError, match="时长或响度"):
        batch_audio.validate_voice_pack(content_id)


def test_voice_validator_rejects_self_consistent_wrong_mp3_format(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    voice_root = tmp_path / "voice-v01"
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    receipt_path = voice_root / "voice-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    wrong_media = dict(receipt["audio"]["mp3_media"])
    wrong_media.update({"codec": "pcm_s24le", "sample_rate": 24000, "bit_rate": 576000})
    receipt["audio"]["mp3_media"] = wrong_media
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    original_probe = batch_audio._probe_audio

    def fake_probe(path: Path):
        return wrong_media if path.name == "voice.mp3" else original_probe(path)

    monkeypatch.setattr(batch_audio, "_probe_audio", fake_probe)

    with pytest.raises(batch_audio.FiveTopicAudioError, match="媒体格式"):
        batch_audio.validate_voice_pack(content_id, root_override=voice_root)


def test_voice_validator_requires_explicit_padding_and_stretch_fields(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    voice_root = tmp_path / "voice-v01"
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    receipt_path = voice_root / "voice-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for field in (
        "original_duration_seconds",
        "end_padding_seconds",
        "padding_method",
        "audio_time_stretching_used",
    ):
        receipt["audio"]["normalization"].pop(field, None)
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_audio.FiveTopicAudioError, match="显式记录"):
        batch_audio.validate_voice_pack(content_id, root_override=voice_root)


def test_voice_validator_rejects_self_consistent_160k_mp3_claim(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    voice_root = tmp_path / "voice-v01"
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    receipt_path = voice_root / "voice-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    wrong_media = dict(receipt["audio"]["mp3_media"])
    wrong_media["bit_rate"] = 160246
    receipt["audio"]["mp3_media"] = wrong_media
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    original_probe = batch_audio._probe_audio

    def fake_probe(path: Path):
        return wrong_media if path.name == "voice.mp3" else original_probe(path)

    monkeypatch.setattr(batch_audio, "_probe_audio", fake_probe)

    with pytest.raises(batch_audio.FiveTopicAudioError, match="媒体格式"):
        batch_audio.validate_voice_pack(content_id, root_override=voice_root)
