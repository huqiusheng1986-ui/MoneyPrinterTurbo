from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = PROJECT_ROOT / "09_泛健康日更" / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

import verify_benchmark_five_topic_asr as batch_asr


PRODUCTION_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-007-five-topic-production-v01"
)


def test_asr_validator_rejects_cloud_device_and_changed_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    temporary_production = tmp_path / "production"
    asr_root = temporary_production / "topics" / content_id / batch_asr.ASR_VERSION
    asr_root.parent.mkdir(parents=True)
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_asr.ASR_VERSION, asr_root
    )
    receipt_path = asr_root / batch_asr.ASR_RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["model"]["device"] = "cloud"
    receipt["model"]["faster_whisper_version"] = "9.9.9"
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    expected_script = "今天记录连续趋势"
    recognized = (asr_root / "recognized-text-v1.txt").read_text(encoding="utf-8").strip()
    monkeypatch.setattr(batch_asr, "PRODUCTION_ROOT", temporary_production)
    monkeypatch.setattr(
        batch_asr,
        "approved_topic_inputs",
        lambda **_: {
            "script": recognized,
            "script_sha256": receipt["script_sha256"],
        },
    )
    monkeypatch.setattr(
        batch_asr,
        "validate_voice_pack",
        lambda _: {
            "audio": {
                "wav_sha256": receipt["source_audio_sha256"],
                "wav_media": {"duration_seconds": 100.0},
            }
        },
    )

    with pytest.raises(batch_asr.FiveTopicAsrError, match="ASR回执绑定"):
        batch_asr.validate_asr_pack(content_id)


def test_asr_validator_rejects_segments_that_disagree_with_recognized_text(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    asr_root = tmp_path / batch_asr.ASR_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_asr.ASR_VERSION, asr_root
    )
    receipt_path = asr_root / batch_asr.ASR_RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["segments"][0]["text"] = "这段文字已被替换，但文本文件没有变。"
    receipt["segments_sha256"] = batch_asr._segments_sha256(receipt["segments"])
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_asr.FiveTopicAsrError, match="ASR分段"):
        batch_asr.validate_asr_pack(content_id, root_override=asr_root)


def test_asr_validator_rejects_punctuation_only_segment_rewrite(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    asr_root = tmp_path / batch_asr.ASR_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_asr.ASR_VERSION, asr_root
    )
    receipt_path = asr_root / batch_asr.ASR_RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["segments"][0]["text"] += "，"
    receipt["segments_sha256"] = batch_asr._segments_sha256(receipt["segments"])
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_asr.FiveTopicAsrError, match="ASR分段"):
        batch_asr.validate_asr_pack(content_id, root_override=asr_root)


def test_asr_validator_rejects_rehashed_legal_internal_boundary_rewrite(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    asr_root = tmp_path / batch_asr.ASR_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_asr.ASR_VERSION, asr_root
    )
    receipt_path = asr_root / batch_asr.ASR_RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    new_boundary = round(receipt["segments"][0]["end_seconds"] - 0.25, 3)
    receipt["segments"][0]["end_seconds"] = new_boundary
    receipt["segments"][1]["start_seconds"] = new_boundary
    receipt["segments_sha256"] = batch_asr._segments_sha256(receipt["segments"])
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_asr.FiveTopicAsrError, match="ASR分段"):
        batch_asr.validate_asr_pack(content_id, root_override=asr_root)


@pytest.mark.parametrize(
    ("segment_index", "field", "value"),
    [
        (0, "start_seconds", -0.1),
        (1, "start_seconds", 10.0),
        (-1, "end_seconds", 99.0),
    ],
)
def test_asr_validator_rejects_invalid_segment_timing(
    tmp_path: Path,
    segment_index: int,
    field: str,
    value: float,
) -> None:
    content_id = "HC20260829-001"
    asr_root = tmp_path / batch_asr.ASR_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_asr.ASR_VERSION, asr_root
    )
    receipt_path = asr_root / batch_asr.ASR_RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["segments"][segment_index][field] = value
    receipt["segments_sha256"] = batch_asr._segments_sha256(receipt["segments"])
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_asr.FiveTopicAsrError, match="ASR分段"):
        batch_asr.validate_asr_pack(content_id, root_override=asr_root)


def test_failed_asr_staging_never_occupies_the_formal_pack(
    tmp_path: Path, monkeypatch
) -> None:
    content_id = "HC20260829-001"
    temporary_production = tmp_path / "production"
    voice_root = temporary_production / "topics" / content_id / "voice-v01"
    voice_root.parent.mkdir(parents=True)
    shutil.copytree(PRODUCTION_ROOT / "topics" / content_id / "voice-v01", voice_root)
    voice_receipt = json.loads(
        (voice_root / "voice-receipt-v1.json").read_text(encoding="utf-8")
    )
    expected_script = (voice_root / "script-v1.txt").read_text(encoding="utf-8").strip()
    monkeypatch.setattr(batch_asr, "PRODUCTION_ROOT", temporary_production)
    monkeypatch.setattr(
        batch_asr,
        "approved_topic_inputs",
        lambda **_: {
            "script": expected_script,
            "script_sha256": voice_receipt["script_sha256"],
        },
    )
    monkeypatch.setattr(batch_asr, "validate_voice_pack", lambda _: voice_receipt)
    monkeypatch.setattr(
        batch_asr, "current_asr_runtime_versions", lambda: {"faster-whisper": "1.1.0", "ctranslate2": "4.7.1"}
    )
    monkeypatch.setattr(batch_asr, "asr_model_file_receipts", lambda: [])

    class MissingTailModel:
        def transcribe(self, *_args, **_kwargs):
            return iter([SimpleNamespace(start=0.0, end=1.0, text="今天")]), None

    with pytest.raises(batch_asr.FiveTopicAsrError, match="拒绝提交"):
        batch_asr._build_one(MissingTailModel(), content_id)

    assert not (
        temporary_production / "topics" / content_id / batch_asr.ASR_VERSION
    ).exists()


def test_asr_verify_only_does_not_rewrite_status(tmp_path: Path, monkeypatch) -> None:
    production = tmp_path / "production"
    topics = production / "topics"
    topics.mkdir(parents=True)
    status_path = production / "batch-status-v1.json"
    status_path.write_text('{"state":"final_review_pending"}\n', encoding="utf-8")
    before = status_path.read_bytes()
    passed = {
        "status": "auxiliary_text_completeness_check_passed",
        "assessment": {"sequence_similarity": 0.95},
    }
    for content_id in batch_asr.EXPECTED_CONTENT_IDS:
        (topics / content_id / batch_asr.VIDEO_VERSION).mkdir(parents=True)
        (topics / content_id / batch_asr.VIDEO_VERSION / "video.mp4").write_bytes(b"draft")
        (topics / content_id / batch_asr.ASR_VERSION).mkdir()

    monkeypatch.setattr(batch_asr, "PRODUCTION_ROOT", production)
    monkeypatch.setattr(batch_asr, "validate_production_batch", lambda **_: {})
    monkeypatch.setattr(batch_asr, "validate_asr_pack", lambda _content_id: passed)

    result = batch_asr.verify_available_asr(verify_only=True)

    assert len(result["completed"]) == 5
    assert status_path.read_bytes() == before
