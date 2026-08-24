from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import wave

from PIL import Image

from app.services.benchmark_card_renderer import (
    ALLOWED_TRANSITIONS,
    DEFAULT_STYLE_PATH,
    ORIGINAL_PALETTE,
    SAFE_TEXT_REGION,
    build_timing_plan,
    plan_audio,
    render_cards,
)
from app.services.benchmark_rewrite import build_rewrite_brief
from app.services.benchmark_topic_catalog import BenchmarkTopic


SUPPORTING_PASSAGE = "在相近条件下连续记录，有助于观察个人变化趋势。"


def _approved_brief():
    topic = BenchmarkTopic(
        title="短期体重变化的观察角度",
        duration="00:50",
        duration_seconds=50,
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
            "medical_review_status": "approved",
            "medical_review_receipt": {
                "receipt_id": "medical-review-001",
                "reviewer": "licensed-reviewer-001",
                "reviewed_at": "2026-08-21T08:00:00+00:00",
            },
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
    )
    cards = {
        "public_title": "体重变化，先看一周趋势",
        "target_duration_seconds": 50,
        "items": [
            {
                "claim": claim,
                "evidence_index": 0,
                "supporting_passage": SUPPORTING_PASSAGE,
            }
            for claim in claims
        ],
    }
    return build_rewrite_brief(topic, evidence, cards)


def _write_silent_wav(path: Path, seconds: float = 0.25) -> None:
    sample_rate = 8000
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(b"\x00\x00" * int(sample_rate * seconds))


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

    audio = plan_audio(
        voice_path=voice,
        voice_rights="original",
        bgm_path=tmp_path / "missing-licensed-bgm.wav",
        bgm_rights="licensed",
    )

    assert audio.mode == "voice_only"
    assert audio.voice.status == "ready"
    assert audio.voice.sha256 == hashlib.sha256(voice.read_bytes()).hexdigest()
    assert audio.bgm.status == "unavailable"
    assert audio.warnings == ("bgm_unavailable_fallback_to_voice_only",)
