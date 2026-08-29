from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest

import app.services.benchmark_five_topic_production as production
from app.services.benchmark_five_topic_production import (
    APPROVAL_STATEMENT,
    FiveTopicProductionError,
    build_storyboard,
    build_subtitle_cues,
    initialize_production_batch,
    normalize_spoken_text,
    render_programmatic_frame,
    validate_production_batch,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REVIEW_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-006-five-topic-medical-review-v01"
)
REVIEWED_AT = "2026-08-29T21:15:00+08:00"


def test_explicit_approval_is_hash_bound_to_all_five_review_items(tmp_path: Path) -> None:
    output = tmp_path / "production"

    result = initialize_production_batch(
        review_root=REVIEW_ROOT,
        output_root=output,
        approval_statement=APPROVAL_STATEMENT,
        reviewer="胡秋生",
        reviewed_at=REVIEWED_AT,
    )

    assert result == {
        "status": "approved_for_draft_production",
        "batch_id": "HB20260829",
        "item_count": 5,
        "output": str(output.resolve()),
        "next_action": "使用已选试听-02原创合成声线生成5条本地配音",
    }
    assert {path.name for path in output.iterdir()} == {
        "batch-status-v1.json",
        "medical-approval-v1.json",
        "topics",
    }
    approval = json.loads(
        (output / "medical-approval-v1.json").read_text(encoding="utf-8")
    )
    assert approval["status"] == "approved_for_draft_production"
    assert approval["reviewer"] == "胡秋生"
    assert approval["reviewed_at"] == REVIEWED_AT
    assert approval["approval_statement"] == APPROVAL_STATEMENT
    assert approval["attestation_method"] == "explicit_current_user_message"
    assert approval["cryptographic_signature_present"] is False
    assert approval["distribution_capability_absent"] is True
    assert len(approval["items"]) == 5

    for index, item in enumerate(approval["items"], start=1):
        content_id = f"HC20260829-{index:03d}"
        source = REVIEW_ROOT / "topics" / content_id
        assert item["content_id"] == content_id
        for key, filename in (
            ("script_sha256", "narration-script-v01.txt"),
            ("manifest_sha256", "manifest-v01.json"),
            ("evidence_sha256", "evidence-v01.json"),
            ("storyboard_sha256", "storyboard-outline-v01.json"),
        ):
            assert item[key] == hashlib.sha256((source / filename).read_bytes()).hexdigest()

    before = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }
    repeated = initialize_production_batch(
        review_root=REVIEW_ROOT,
        output_root=output,
        approval_statement=APPROVAL_STATEMENT,
        reviewer="胡秋生",
        reviewed_at=REVIEWED_AT,
    )
    after = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }
    assert repeated == result
    assert after == before


@pytest.mark.parametrize(
    ("statement", "reviewer"),
    (
        ("批准上一条内容，审核者：胡秋生", "胡秋生"),
        (APPROVAL_STATEMENT, "其他人"),
    ),
)
def test_approval_rejects_scope_or_reviewer_drift(
    tmp_path: Path, statement: str, reviewer: str
) -> None:
    with pytest.raises(FiveTopicProductionError, match="批准|审核者"):
        initialize_production_batch(
            review_root=REVIEW_ROOT,
            output_root=tmp_path / "production",
            approval_statement=statement,
            reviewer=reviewer,
            reviewed_at=REVIEWED_AT,
        )


def test_approval_rejects_a_changed_review_artifact(tmp_path: Path) -> None:
    changed = tmp_path / "review"
    shutil.copytree(REVIEW_ROOT, changed)
    script = changed / "topics" / "HC20260829-001" / "narration-script-v01.txt"
    script.write_text(script.read_text(encoding="utf-8") + "改稿", encoding="utf-8")

    with pytest.raises(FiveTopicProductionError, match="哈希|完整性"):
        initialize_production_batch(
            review_root=changed,
            output_root=tmp_path / "production",
            approval_statement=APPROVAL_STATEMENT,
            reviewer="胡秋生",
            reviewed_at=REVIEWED_AT,
        )


def test_subtitle_and_storyboard_cover_each_approved_script_without_overflow() -> None:
    for index in range(1, 6):
        content_id = f"HC20260829-{index:03d}"
        topic_root = REVIEW_ROOT / "topics" / content_id
        script = (topic_root / "narration-script-v01.txt").read_text(
            encoding="utf-8"
        ).strip()
        outline = json.loads(
            (topic_root / "storyboard-outline-v01.json").read_text(encoding="utf-8")
        )

        cues = build_subtitle_cues(script, duration_seconds=42.0)
        storyboard = build_storyboard(
            content_id=content_id,
            outline=outline,
            duration_seconds=42.0,
            cues=cues,
        )

        assert normalize_spoken_text("".join(cue["text"] for cue in cues)) == (
            normalize_spoken_text(script)
        )
        assert all(1 <= len(cue["text"]) <= 18 for cue in cues)
        assert all(normalize_spoken_text(cue["text"]) for cue in cues)
        assert cues[0]["start_seconds"] >= 0
        assert cues[-1]["end_seconds"] <= 42.0
        assert storyboard["canvas"] == [1080, 1920]
        assert storyboard["fps"] == 24
        assert storyboard["duration_seconds"] == 42.0
        assert len(storyboard["phases"]) == 7
        assert storyboard["phases"][0]["start_seconds"] == 0.0
        assert storyboard["phases"][-1]["end_seconds"] == 42.0
        assert storyboard["ai_voice_disclosure"] == "AI配音"
        assert storyboard["distribution_capability_absent"] is True


def test_all_five_programmatic_visuals_render_every_card_without_target_media() -> None:
    for index in range(1, 6):
        content_id = f"HC20260829-{index:03d}"
        topic_root = REVIEW_ROOT / "topics" / content_id
        script = (topic_root / "narration-script-v01.txt").read_text(
            encoding="utf-8"
        ).strip()
        outline = json.loads(
            (topic_root / "storyboard-outline-v01.json").read_text(encoding="utf-8")
        )
        cues = build_subtitle_cues(script, duration_seconds=42.0)
        storyboard = build_storyboard(
            content_id=content_id,
            outline=outline,
            duration_seconds=42.0,
            cues=cues,
        )

        assert storyboard["source_media_policy"] == {
            "target_account_media_used": False,
            "target_account_voice_copied_or_cloned": False,
            "reference_audio_used": False,
            "programmatic_visuals_only": True,
        }
        for phase in storyboard["phases"]:
            midpoint = (phase["start_seconds"] + phase["end_seconds"]) / 2
            frame = render_programmatic_frame(storyboard, time_seconds=midpoint)
            assert frame.mode == "RGB"
            assert frame.size == (540, 960)
            assert frame.getbbox() == (0, 0, 540, 960)


def test_asr_completeness_allows_minor_recognition_error_but_rejects_missing_tail() -> None:
    expected = "今天记录饮水盐分进食排便连续趋势再判断"
    one_character_error = "今天记录饮水盐粉进食排便连续趋势再判断"
    missing_tail = "今天记录饮水盐分进食排便"

    accepted = production.assess_asr_completeness(expected, one_character_error)
    rejected = production.assess_asr_completeness(expected, missing_tail)

    assert accepted == {
        "status": "auxiliary_text_completeness_check_passed",
        "normalized_expected_length": 19,
        "normalized_recognized_length": 19,
        "length_ratio": 1.0,
        "sequence_similarity": 0.947368,
        "thresholds": {
            "minimum_length_ratio": 0.9,
            "maximum_length_ratio": 1.1,
            "minimum_sequence_similarity": 0.9,
        },
    }
    assert rejected["status"] == "auxiliary_text_completeness_check_failed"
    assert rejected["length_ratio"] == 0.631579
    assert rejected["sequence_similarity"] == 0.774194


def test_persisted_approval_cannot_self_attest_a_changed_reviewer(tmp_path: Path) -> None:
    output = tmp_path / "production"
    initialize_production_batch(
        review_root=REVIEW_ROOT,
        output_root=output,
        approval_statement=APPROVAL_STATEMENT,
        reviewer="胡秋生",
        reviewed_at=REVIEWED_AT,
    )
    approval_path = output / "medical-approval-v1.json"
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    changed_statement = "批准本批次其他内容，审核者：其他人"
    approval["reviewer"] = "其他人"
    approval["approval_statement"] = changed_statement
    approval["approval_statement_sha256"] = hashlib.sha256(
        changed_statement.encode("utf-8")
    ).hexdigest()
    approval_path.write_text(
        json.dumps(approval, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(FiveTopicProductionError, match="批准|审核者"):
        validate_production_batch(review_root=REVIEW_ROOT, output_root=output)


def test_package_artifact_rejects_an_internal_symlink_escape(tmp_path: Path) -> None:
    package = tmp_path / "package"
    package.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside-media")
    linked = package / "video.mp4"
    try:
        linked.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    with pytest.raises(FiveTopicProductionError, match="链接|重解析|越界"):
        production.safe_package_artifact(package, "video.mp4")


def test_failed_post_promotion_state_update_rolls_pack_back_to_staging(
    tmp_path: Path,
) -> None:
    staging = tmp_path / ".pack.staging-test"
    destination = tmp_path / "pack"
    staging.mkdir()
    (staging / "receipt.json").write_text("{}\n", encoding="utf-8")

    def validate(candidate: Path) -> str:
        assert candidate == staging
        return "validated"

    def fail_state_update() -> None:
        raise RuntimeError("status write failed")

    with pytest.raises(RuntimeError, match="status write failed"):
        production.promote_validated_directory(
            staging=staging,
            destination=destination,
            validate_staging=validate,
            after_promote=fail_state_update,
        )

    assert staging.is_dir()
    assert (staging / "receipt.json").is_file()
    assert not destination.exists()


def test_caption_timing_is_checked_against_local_asr_segment_times() -> None:
    segments = [
        {"start_seconds": 0.0, "end_seconds": 2.0, "text": "今天记录"},
        {"start_seconds": 2.0, "end_seconds": 4.0, "text": "连续趋势"},
    ]
    aligned = [
        {"start_seconds": 0.0, "end_seconds": 2.0, "text": "今天记录"},
        {"start_seconds": 2.0, "end_seconds": 4.0, "text": "连续趋势"},
    ]
    badly_shifted = [
        {"start_seconds": 0.0, "end_seconds": 0.5, "text": "今天记录"},
        {"start_seconds": 0.5, "end_seconds": 1.0, "text": "连续趋势"},
    ]

    accepted = production.assess_caption_timing(
        aligned, segments, duration_seconds=4.0
    )
    rejected = production.assess_caption_timing(
        badly_shifted, segments, duration_seconds=4.0
    )

    assert accepted == {
        "status": "caption_timing_check_passed",
        "method": "local_asr_segment_character_projection",
        "speech_start_seconds": 0.0,
        "speech_end_seconds": 4.0,
        "maximum_boundary_deviation_seconds": 0.0,
        "mean_boundary_deviation_seconds": 0.0,
        "maximum_allowed_deviation_seconds": 2.0,
        "human_listening_still_required": True,
    }
    assert rejected["status"] == "caption_timing_check_failed"
    assert rejected["maximum_boundary_deviation_seconds"] == 3.0


def test_trend_chart_explicitly_labels_values_as_illustrative_records(
    monkeypatch,
) -> None:
    drawn_text: list[str] = []

    class RecordingDraw:
        def rounded_rectangle(self, *_args, **_kwargs):
            return None

        def text(self, _position, value, **_kwargs):
            drawn_text.append(value)

        def line(self, *_args, **_kwargs):
            return None

        def ellipse(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(production, "_font", lambda *_args, **_kwargs: None)

    production._draw_trend_chart(
        RecordingDraw(), 0.5, label="连续趋势", color="#E97048"
    )

    assert "示意记录" in drawn_text
