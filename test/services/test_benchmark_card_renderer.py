from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import wave

from PIL import Image
import pytest

from app.services.benchmark_card_renderer import (
    ALLOWED_TRANSITIONS,
    DEFAULT_STYLE_PATH,
    ORIGINAL_PALETTE,
    SAFE_TEXT_REGION,
    CardRenderError,
    assemble_episode,
    build_timing_plan,
    plan_audio,
    render_cards,
    validate_episode_inputs,
    verify_draft,
)
from app.services.benchmark_rewrite import (
    build_rewrite_brief,
    compute_review_subject_sha256,
)
from app.services.benchmark_topic_catalog import BenchmarkTopic


SUPPORTING_PASSAGE = "在相近条件下连续记录，有助于观察个人变化趋势。"


def _approved_brief(*, card_count: int = 6, duration: int = 50):
    topic = BenchmarkTopic(
        title="短期体重变化的观察角度",
        duration=f"00:{duration:02d}",
        duration_seconds=duration,
        public_metric=128000,
        abstract_topic="日常记录与趋势观察",
        source_label="公开账号页可见条目",
        observed_at=datetime(2026, 8, 24, tzinfo=timezone.utc),
        risk_flags=(),
    )
    snapshot = f"成年人日常记录可采用固定条件。{SUPPORTING_PASSAGE}"
    evidence = [
        {
            "title": "成年人日常记录建议",
            "publisher": "公共卫生资料库",
            "url": "https://www.who.int/publications/daily-recording",
            "published_at": "2026-08-01",
            "source_snapshot": snapshot,
            "source_snapshot_hash": hashlib.sha256(
                snapshot.encode("utf-8")
            ).hexdigest(),
            "verification_status": "verified",
            "checked_by": "reviewer-001",
            "checked_at": "2026-08-20T08:00:00+00:00",
            "supporting_passages": [SUPPORTING_PASSAGE],
            "human_medical_review_required": True,
            "medical_review_status": "pending",
            "medical_review_receipt": None,
            "source_kind": "independent_authority",
        }
    ]
    claims = (
        "起床后在相近条件下记录一次。",
        "把当天的睡眠时长一并记下。",
        "留意前一天的饮食时间是否不同。",
        "观察当天活动量有没有明显变化。",
        "用同一种方式连续记录七天。",
        "再比较这一周记录里的变化范围。",
        "把记录时间固定在每天同一时段。",
        "将特殊作息单独标记在记录旁边。",
        "先观察连续数据再描述个人趋势。",
        "需要判断时带上完整记录咨询专业人员。",
    )
    cards = {
        "public_title": "体重变化，先看一周趋势",
        "target_duration_seconds": duration,
        "items": [
            {
                "claim": claim,
                "evidence_index": 0,
                "supporting_passage": SUPPORTING_PASSAGE,
            }
            for claim in claims[:card_count]
        ],
    }
    pending = build_rewrite_brief(topic, evidence, cards)
    evidence[0]["medical_review_status"] = "approved"
    evidence[0]["medical_review_receipt"] = {
        "receipt_id": "medical-review-001",
        "reviewer": "licensed-reviewer-001",
        "reviewed_at": "2026-08-21T08:00:00+00:00",
        "review_subject_sha256": compute_review_subject_sha256(pending),
    }
    return build_rewrite_brief(topic, evidence, cards)


def _write_silent_wav(path: Path, seconds: float = 0.25) -> None:
    sample_rate = 8000
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(b"\x00\x00" * int(sample_rate * seconds))


def _write_audio_receipt(
    path: Path,
    audio_path: Path,
    *,
    kind: str,
    expected_sha256: str | None = None,
    benchmark_source: bool = False,
) -> Path:
    payload = {
        "schema": "approved-audio-asset-v1",
        "asset_kind": kind,
        "expected_sha256": expected_sha256
        or hashlib.sha256(audio_path.read_bytes()).hexdigest(),
        "rights_basis": "original_creation" if kind == "voice" else "licensed_library",
        "provenance_id": f"provenance-{kind}-001",
        "benchmark_source": benchmark_source,
        "allowed_purpose": "health-card-episode-render",
        "approval_status": "approved",
        "approved_by": "asset-reviewer-001",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_render_cards_are_deterministic_safe_original_1080x1920(tmp_path: Path):
    """A wrong canvas, clipped copy, reordered card, or copied palette must fail."""
    brief = _approved_brief()
    first = render_cards(brief, tmp_path / "first", style_path=DEFAULT_STYLE_PATH)
    second = render_cards(brief, tmp_path / "second", style_path=DEFAULT_STYLE_PATH)

    assert len(first) == 6
    assert [card.sequence for card in first] == [1, 2, 3, 4, 5, 6]
    assert [card.claim for card in first] == [card.claim for card in brief.cards]
    assert [card.sha256 for card in first] == [card.sha256 for card in second]
    assert ORIGINAL_PALETTE == {
        "cream": "#F3E6CE",
        "deep_teal": "#123F43",
        "coral": "#D96C5F",
        "mustard": "#D5A43A",
        "sage": "#78917C",
        "ink": "#263638",
    }

    safe_left, safe_top, safe_right, safe_bottom = SAFE_TEXT_REGION
    for rendered in first:
        with Image.open(rendered.path) as image:
            assert image.size == (1080, 1920)
            colors = set(image.convert("RGB").getdata())
        assert (
            tuple(
                int(ORIGINAL_PALETTE["cream"][offset : offset + 2], 16)
                for offset in (1, 3, 5)
            )
            in colors
        )
        assert (
            tuple(
                int(ORIGINAL_PALETTE["deep_teal"][offset : offset + 2], 16)
                for offset in (1, 3, 5)
            )
            in colors
        )
        assert (
            tuple(int(rendered.accent[offset : offset + 2], 16) for offset in (1, 3, 5))
            in colors
        )
        for left, top, right, bottom in rendered.text_boxes.values():
            assert safe_left <= left < right <= safe_right
            assert safe_top <= top < bottom <= safe_bottom


def test_render_cards_revalidates_a_directly_forged_approved_brief(
    tmp_path: Path,
) -> None:
    """Removing the Task 2 rebuild gate would render prohibited medication advice."""
    approved = _approved_brief()
    forged = replace(
        approved,
        cards=tuple(replace(card, claim="建议停药") for card in approved.cards),
    )
    forged_receipt = replace(
        forged.evidence[0].medical_review_receipt,
        review_subject_sha256=compute_review_subject_sha256(forged),
    )
    forged = replace(
        forged,
        evidence=(
            replace(
                forged.evidence[0],
                medical_review_receipt=forged_receipt,
            ),
        ),
    )

    with pytest.raises(CardRenderError, match="禁止公开使用"):
        render_cards(forged, tmp_path / "forged")


def test_render_cards_rechecks_originality_against_the_bound_topic(
    tmp_path: Path,
) -> None:
    """Removing originality binding would render a source-title copy as approved."""
    approved = _approved_brief()
    copied = replace(approved, public_title=approved.topic.title)
    copied_receipt = replace(
        copied.evidence[0].medical_review_receipt,
        review_subject_sha256=compute_review_subject_sha256(copied),
    )
    copied = replace(
        copied,
        evidence=(
            replace(
                copied.evidence[0],
                medical_review_receipt=copied_receipt,
            ),
        ),
    )

    with pytest.raises(CardRenderError, match="原创"):
        render_cards(copied, tmp_path / "copied")


def test_timing_is_ordered_bounded_and_uses_only_allowed_transitions(tmp_path: Path):
    """Timing drift, card shuffling, and unsupported transitions must fail."""
    brief = _approved_brief()
    rendered = render_cards(brief, tmp_path / "cards", style_path=DEFAULT_STYLE_PATH)

    plan = build_timing_plan(brief, rendered)

    assert plan["total_duration_seconds"] == 50
    assert 35 <= plan["total_duration_seconds"] <= 70
    assert [item["sequence"] for item in plan["cards"]] == [1, 2, 3, 4, 5, 6]
    assert plan["cards"][0]["start_seconds"] == 0
    assert plan["cards"][-1]["end_seconds"] == 50
    assert all(item["transition"] in ALLOWED_TRANSITIONS for item in plan["cards"])
    assert all(item["end_seconds"] > item["start_seconds"] for item in plan["cards"])


def test_missing_bgm_falls_back_to_voice_only_without_losing_voice(tmp_path: Path):
    """An unavailable optional BGM must never abort or discard a valid voice track."""
    voice = tmp_path / "original-voice.wav"
    _write_silent_wav(voice)
    voice_receipt = _write_audio_receipt(
        tmp_path / "voice-receipt.json", voice, kind="voice"
    )
    missing_bgm = tmp_path / "missing-licensed-bgm.wav"
    bgm_receipt = _write_audio_receipt(
        tmp_path / "bgm-receipt.json",
        voice,
        kind="bgm",
        expected_sha256="1" * 64,
    )

    audio = plan_audio(
        voice_path=voice,
        voice_receipt=voice_receipt,
        bgm_path=missing_bgm,
        bgm_receipt=bgm_receipt,
        staging_dir=tmp_path / "private-audio",
    )

    assert audio.mode == "voice_only"
    assert audio.voice.status == "ready"
    assert audio.voice.sha256 == hashlib.sha256(voice.read_bytes()).hexdigest()
    assert audio.voice.path is not None
    assert audio.voice.path.parent == tmp_path / "private-audio"
    assert audio.voice.path != voice
    assert audio.bgm.status == "unavailable"
    assert audio.warnings == ("bgm_unavailable_fallback_to_voice_only",)


@pytest.mark.parametrize("card_count", [6, 10])
def test_renderer_accepts_both_card_count_boundaries(tmp_path: Path, card_count: int):
    """An off-by-one renderer must not reject either contract boundary."""
    brief = _approved_brief(card_count=card_count)

    rendered = render_cards(brief, tmp_path / f"cards-{card_count}")
    timing = build_timing_plan(brief, rendered)

    assert len(rendered) == card_count
    assert [item["sequence"] for item in timing["cards"]] == list(
        range(1, card_count + 1)
    )


def test_audio_staging_binds_verified_bytes_against_source_mutation(tmp_path: Path):
    """Encoding must use a private verified copy, never a later-mutated source path."""
    voice = tmp_path / "original-voice.wav"
    _write_silent_wav(voice)
    original = voice.read_bytes()
    receipt = _write_audio_receipt(tmp_path / "voice-receipt.json", voice, kind="voice")

    audio = plan_audio(
        voice_path=voice,
        voice_receipt=receipt,
        staging_dir=tmp_path / "private-audio",
    )
    voice.write_bytes(b"mutated after validation")

    assert audio.voice.path is not None
    assert audio.voice.path.read_bytes() == original
    assert audio.voice.sha256 == hashlib.sha256(original).hexdigest()


@pytest.mark.parametrize("failure", ["missing_receipt", "hash", "benchmark"])
def test_audio_rejects_unproven_or_benchmark_assets(tmp_path: Path, failure: str):
    """A declaration without byte/provenance proof must never authorize audio."""
    voice = tmp_path / "voice.wav"
    _write_silent_wav(voice)
    receipt = None
    if failure != "missing_receipt":
        receipt = _write_audio_receipt(
            tmp_path / "voice-receipt.json",
            voice,
            kind="voice",
            expected_sha256="0" * 64 if failure == "hash" else None,
            benchmark_source=failure == "benchmark",
        )

    with pytest.raises(CardRenderError):
        plan_audio(
            voice_path=voice,
            voice_receipt=receipt,
            staging_dir=tmp_path / "private-audio",
        )

    assert not (tmp_path / "private-audio" / "voice.wav").exists()


def test_audio_rejects_benchmark_quarantine_paths(tmp_path: Path):
    """Even an otherwise matching receipt cannot release quarantined reference audio."""
    quarantine = tmp_path / "benchmark-quarantine"
    quarantine.mkdir()
    voice = quarantine / "voice.wav"
    _write_silent_wav(voice)
    receipt = _write_audio_receipt(tmp_path / "voice-receipt.json", voice, kind="voice")

    with pytest.raises(CardRenderError, match="隔离"):
        plan_audio(
            voice_path=voice,
            voice_receipt=receipt,
            staging_dir=tmp_path / "private-audio",
        )


def test_episode_input_validation_rejects_mutated_cards_and_noncontiguous_timing(
    tmp_path: Path,
):
    """Assembly must fail before encoding when bytes or timing no longer match."""
    brief = _approved_brief(duration=35)
    rendered = render_cards(brief, tmp_path / "cards")
    timing = build_timing_plan(brief, rendered)
    with Image.open(rendered[0].path) as source:
        mutated = source.copy()
    mutated.putpixel((0, 0), (0, 0, 0))
    mutated.save(rendered[0].path)

    with pytest.raises(CardRenderError, match="哈希"):
        validate_episode_inputs(rendered, timing, plan_audio())

    rendered = render_cards(brief, tmp_path / "fresh-cards")
    broken_timing = deepcopy(timing)
    broken_timing["cards"][1]["start_seconds"] = 6.0
    broken_timing["cards"][1]["duration_seconds"] = round(
        broken_timing["cards"][1]["end_seconds"] - 6.0, 3
    )
    with pytest.raises(CardRenderError, match="连续"):
        validate_episode_inputs(rendered, broken_timing, plan_audio())


def test_real_assembly_returns_verified_draft_binding(tmp_path: Path):
    """A successful encode must be rebound to measured MP4 bytes and geometry."""
    brief = _approved_brief(duration=35)
    rendered = render_cards(brief, tmp_path / "cards")
    timing = build_timing_plan(brief, rendered)
    draft = tmp_path / "draft.mp4"
    voice = tmp_path / "voice.wav"
    _write_silent_wav(voice)
    audio = plan_audio(
        voice_path=voice,
        voice_receipt=_write_audio_receipt(
            tmp_path / "voice-receipt.json", voice, kind="voice"
        ),
        staging_dir=tmp_path / "private-audio",
    )

    result = assemble_episode(rendered, timing, draft, audio, fps=1)

    assert result.audio.mode == "voice_only"
    assert result.draft.path == draft
    assert result.draft.sha256 == hashlib.sha256(draft.read_bytes()).hexdigest()
    assert result.draft.bytes == draft.stat().st_size > 0
    assert (result.draft.width, result.draft.height) == (1080, 1920)
    assert result.draft.duration_seconds == pytest.approx(35.0, abs=0.1)
    assert result.draft.fps == pytest.approx(1.0, abs=0.01)
    assert result.draft.has_audio is True


def test_runtime_audio_failures_retry_voice_only_then_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Lazy mux failures must shed BGM, then voice, while preserving the video."""
    brief = _approved_brief(duration=35)
    rendered = render_cards(brief, tmp_path / "cards")
    timing = build_timing_plan(brief, rendered)
    voice = tmp_path / "voice.wav"
    bgm = tmp_path / "bgm.wav"
    _write_silent_wav(voice)
    _write_silent_wav(bgm)
    audio = plan_audio(
        voice_path=voice,
        voice_receipt=_write_audio_receipt(
            tmp_path / "voice-receipt.json", voice, kind="voice"
        ),
        bgm_path=bgm,
        bgm_receipt=_write_audio_receipt(
            tmp_path / "bgm-receipt.json", bgm, kind="bgm"
        ),
        staging_dir=tmp_path / "private-audio",
    )

    from app.services import video as video_service

    real_writer = video_service._write_videofile_with_codec_fallback
    calls = 0

    def fail_two_audio_attempts(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise RuntimeError("simulated lazy audio mux failure")
        return real_writer(*args, **kwargs)

    monkeypatch.setattr(
        video_service, "_write_videofile_with_codec_fallback", fail_two_audio_attempts
    )

    result = assemble_episode(rendered, timing, tmp_path / "draft.mp4", audio, fps=1)

    assert calls == 3
    assert result.audio.mode == "silent"
    assert result.audio.bgm.status == "runtime_failed"
    assert result.audio.voice.status == "runtime_failed"
    assert result.audio.warnings[-2:] == (
        "bgm_runtime_failure_fallback_to_voice_only",
        "voice_runtime_failure_fallback_to_silent",
    )
    assert result.draft.bytes > 0
    assert not list(tmp_path.glob(".draft.attempt-*.mp4"))


def test_draft_probe_rejects_actual_duration_outside_35_to_70_contract(
    tmp_path: Path,
):
    """Frame tolerance cannot admit an MP4 whose measured duration is below 35s."""
    from moviepy import ColorClip

    from app.services import video as video_service

    draft = tmp_path / "too-short.mp4"
    clip = ColorClip((1080, 1920), color=(18, 63, 67)).with_duration(34)
    try:
        video_service._write_videofile_with_codec_fallback(
            clip,
            str(draft),
            codec=video_service._get_configured_video_codec(),
            fps=1,
            audio=False,
            logger=None,
        )
    finally:
        clip.close()

    with pytest.raises(CardRenderError, match="35到70"):
        verify_draft(draft, expected_duration=35, expected_fps=1)


def test_draft_probe_accepts_actual_70_second_upper_boundary(tmp_path: Path):
    """The inclusive upper contract boundary must survive a real MP4 probe."""
    from moviepy import ColorClip

    from app.services import video as video_service

    draft = tmp_path / "upper-bound.mp4"
    clip = ColorClip((1080, 1920), color=(18, 63, 67)).with_duration(70)
    try:
        video_service._write_videofile_with_codec_fallback(
            clip,
            str(draft),
            codec=video_service._get_configured_video_codec(),
            fps=1,
            audio=False,
            logger=None,
        )
    finally:
        clip.close()

    receipt = verify_draft(draft, expected_duration=70, expected_fps=1)

    assert receipt.duration_seconds == pytest.approx(70.0, abs=0.1)
    assert receipt.width == 1080
    assert receipt.height == 1920
