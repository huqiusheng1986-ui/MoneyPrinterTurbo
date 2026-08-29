from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = PROJECT_ROOT / "09_泛健康日更" / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

import render_benchmark_five_topic_videos as batch_video


PRODUCTION_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-007-five-topic-production-v01"
)


def test_verify_only_failure_does_not_mutate_batch_status(
    tmp_path: Path, monkeypatch
) -> None:
    production = tmp_path / "production"
    topics = production / "topics"
    topics.mkdir(parents=True)
    status_path = production / "batch-status-v1.json"
    status = {
        "schema": "benchmark-five-topic-production-status-v1",
        "batch_id": "HB20260829",
        "medical_approval": "approved",
        "voice_selection": "试听-02",
        "items": [
            {
                "content_id": content_id,
                "state": "automatic_qa_complete",
                "next_action": "independent_human_review",
            }
            for content_id in batch_video.EXPECTED_CONTENT_IDS
        ],
        "distribution_capability_absent": True,
    }
    status_path.write_text(
        json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    before = status_path.read_bytes()
    for content_id in batch_video.EXPECTED_CONTENT_IDS:
        (topics / content_id / batch_video.VIDEO_VERSION).mkdir(parents=True)

    monkeypatch.setattr(batch_video, "PRODUCTION_ROOT", production)
    monkeypatch.setattr(batch_video, "validate_production_batch", lambda **_: {})

    def fail_validation(content_id: str):
        raise batch_video.FiveTopicVideoError(f"{content_id} invalid")

    monkeypatch.setattr(batch_video, "validate_video_pack", fail_validation)

    result = batch_video.render_available_videos(verify_only=True)

    assert len(result["failures"]) == 5
    assert status_path.read_bytes() == before


def test_video_validator_rejects_srt_that_disagrees_with_storyboard(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    video_root = tmp_path / batch_video.VIDEO_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_video.VIDEO_VERSION,
        video_root,
    )
    subtitle_path = video_root / "subtitles.srt"
    subtitle_path.write_text(
        "1\n00:00:00,000 --> 00:00:00,100\n被篡改的字幕\n",
        encoding="utf-8",
    )
    receipt_path = video_root / "render-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["subtitle_sha256"] = batch_video.sha256_file(subtitle_path)
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_video.FiveTopicVideoError, match="SRT"):
        batch_video.validate_video_pack(content_id, root_override=video_root)


def test_video_validator_rejects_synchronized_srt_and_storyboard_rewrite(
    tmp_path: Path,
) -> None:
    content_id = "HC20260829-001"
    video_root = tmp_path / batch_video.VIDEO_VERSION
    shutil.copytree(
        PRODUCTION_ROOT / "topics" / content_id / batch_video.VIDEO_VERSION,
        video_root,
    )
    subtitle_path = video_root / "subtitles.srt"
    subtitle_text = subtitle_path.read_text(encoding="utf-8")
    subtitle_path.write_text(
        subtitle_text.replace("今天上秤，", "今日上秤，", 1), encoding="utf-8"
    )
    storyboard_path = video_root / "storyboard-v1.json"
    storyboard = json.loads(storyboard_path.read_text(encoding="utf-8"))
    storyboard["subtitle_cues"][0]["text"] = "今日上秤，"
    storyboard_path.write_text(
        json.dumps(storyboard, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    receipt_path = video_root / "render-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["subtitle_sha256"] = batch_video.sha256_file(subtitle_path)
    receipt["storyboard_sha256"] = batch_video.sha256_file(storyboard_path)
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(batch_video.FiveTopicVideoError, match="批准稿|规范"):
        batch_video.validate_video_pack(content_id, root_override=video_root)
