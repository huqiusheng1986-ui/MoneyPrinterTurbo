from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from app.services.benchmark_2p5d_sample import build_storyboard, build_subtitle_cues


def _module():
    try:
        return importlib.import_module("app.services.benchmark_neural_voice_audition")
    except ModuleNotFoundError:
        pytest.fail("自然口播编排模块尚未实现")


def test_delivery_sections_preserve_approved_copy_and_add_the_existing_safety_footer() -> None:
    """Dropping or rewriting approved cue text would bypass the medical text gate."""
    module = _module()
    approved_cues = build_subtitle_cues()
    storyboard = build_storyboard()

    sections = module.build_delivery_sections(approved_cues, storyboard)

    delivered_original = [
        cue["text"]
        for section in sections
        for cue in section.cues
        if cue["source"] == "approved_transcript"
    ]
    assert delivered_original == [cue["text"] for cue in approved_cues]
    safety_cues = sections[-1].cues
    assert [cue["text"] for cue in safety_cues] == storyboard["safety_footer_lines"]
    assert "".join(cue["text"] for cue in safety_cues) == storyboard["safety_footer"]
    assert all(
        cue["source"] == "approved_storyboard_safety_footer" for cue in safety_cues
    )
    assert len({section.rate_percent for section in sections}) >= 3
    assert sections[-1].rate_percent < sections[0].rate_percent


def test_composed_timeline_offsets_subtitles_by_real_audio_and_designed_pauses() -> None:
    """Ignoring inter-section pauses would make every later subtitle appear early."""
    module = _module()
    rendered = [
        module.RenderedSection(
            section_id="hook",
            duration_seconds=3.0,
            pause_after_seconds=0.4,
            cues=(module.LocalCue("第一句", 0.1, 1.2), module.LocalCue("第二句", 1.2, 2.8)),
        ),
        module.RenderedSection(
            section_id="conclusion",
            duration_seconds=2.0,
            pause_after_seconds=0.6,
            cues=(module.LocalCue("第三句", 0.2, 1.9),),
        ),
    ]

    timeline = module.compose_timeline(rendered, leading_silence_seconds=0.5)

    assert timeline.cues == (
        module.TimelineCue("第一句", 0.6, 1.7),
        module.TimelineCue("第二句", 1.7, 3.3),
        module.TimelineCue("第三句", 4.1, 5.8),
    )
    assert timeline.duration_seconds == pytest.approx(6.5)


def test_storyboard_is_retimed_to_audio_without_losing_phase_order() -> None:
    """Keeping the old 36.5-second phase bounds would desynchronise a new narration."""
    module = _module()
    storyboard = build_storyboard()
    cues = (
        module.TimelineCue("一", 0.4, 3.2),
        module.TimelineCue("二", 3.2, 7.0),
        module.TimelineCue("三", 7.4, 11.0),
        module.TimelineCue("四", 11.2, 15.0),
        module.TimelineCue("五", 15.2, 18.0),
        module.TimelineCue("六", 18.2, 22.0),
        module.TimelineCue("七", 22.4, 25.0),
        module.TimelineCue("八", 25.2, 29.0),
        module.TimelineCue("九", 29.0, 32.0),
        module.TimelineCue("十", 32.4, 36.0),
        module.TimelineCue("安全提示", 36.5, 42.0),
    )

    retimed = module.retime_storyboard(storyboard, cues, duration_seconds=42.8)

    phases = retimed["phases"]
    assert [phase["id"] for phase in phases] == [
        "hook",
        "multiple_causes",
        "sleep",
        "activity",
        "three_day_log",
        "conclusion",
    ]
    assert phases[0]["end_seconds"] == pytest.approx(3.2)
    assert phases[-1]["end_seconds"] == pytest.approx(42.8)
    assert all(
        phases[index]["end_seconds"] == phases[index + 1]["start_seconds"]
        for index in range(len(phases) - 1)
    )
    assert retimed["duration_seconds"] == pytest.approx(42.8)


def test_delivery_text_uses_punctuation_as_direction_without_rewriting_words() -> None:
    """Adding persuasive copy during TTS preparation would alter the approved script."""
    module = _module()
    section = module.DeliverySection(
        section_id="hook",
        cues=(
            {"sequence": 1, "text": "你有没有这样的一种感觉", "source": "approved_transcript"},
            {"sequence": 2, "text": "吃完饭之后整个人就开始犯困", "source": "approved_transcript"},
        ),
        rate_percent=4,
        pitch_hz=-1,
        pause_after_seconds=0.3,
    )

    text = module.build_delivery_text(section)

    assert text == "你有没有这样的一种感觉？吃完饭之后整个人就开始犯困。"
    assert text.replace("？", "").replace("。", "") == "".join(
        cue["text"] for cue in section.cues
    )


def test_edge_srt_is_bound_back_to_approved_text_instead_of_provider_punctuation() -> None:
    """Trusting provider subtitle text could silently change the reviewed copy."""
    module = _module()
    srt = """1
00:00:00,100 --> 00:00:02,500
你有没有这样的一种感觉？

2
00:00:02,500 --> 00:00:06,200
吃完饭之后整个人就开始犯困。
"""

    cues = module.parse_edge_srt(
        srt,
        ("你有没有这样的一种感觉", "吃完饭之后整个人就开始犯困"),
    )

    assert cues == (
        module.LocalCue("你有没有这样的一种感觉", 0.1, 2.5),
        module.LocalCue("吃完饭之后整个人就开始犯困", 2.5, 6.2),
    )

    with pytest.raises(module.NeuralVoiceAuditionError, match="approved cue"):
        module.parse_edge_srt(srt, ("不同文本", "吃完饭之后整个人就开始犯困"))


def test_timeline_srt_uses_audio_driven_times_beyond_the_old_video_duration(
    tmp_path: Path,
) -> None:
    """Reusing the old fixed-duration SRT writer would reject or truncate the safety cue."""
    module = _module()
    destination = tmp_path / "subtitles.srt"
    cues = (
        module.TimelineCue("开头", 0.45, 2.8),
        module.TimelineCue("安全提示", 36.5, 42.0),
    )

    module.write_timeline_srt(destination, cues, duration_seconds=42.8)

    payload = destination.read_text(encoding="utf-8")
    assert "00:00:00,450 --> 00:00:02,800" in payload
    assert "00:00:36,500 --> 00:00:42,000" in payload
    assert payload.count("-->") == 2


def test_conversational_rewrite_is_short_spoken_language_with_dynamic_delivery() -> None:
    """Keeping editorial sentences would preserve the artificial copy-reading cadence."""
    module = _module()

    sections = module.build_conversational_delivery_sections(build_storyboard())
    cues = [cue for section in sections for cue in section.cues]
    full_text = "".join(str(cue["text"]) for cue in cues)

    assert all(len(str(cue["text"])) <= 18 for cue in cues)
    assert "眼皮就开始打架" in full_text
    assert "先别急，真不一定" in full_text
    assert "昨晚没睡踏实" in full_text
    assert "上午又一直坐着" in full_text
    assert "睡得怎么样" in full_text and "饭后有没有走动" in full_text
    assert "不是给自己下诊断" in full_text
    assert "咨询医生或医疗专业人员" in full_text
    assert len({section.rate_percent for section in sections}) >= 5
    assert sections[-1].rate_percent == min(
        section.rate_percent for section in sections
    )
    assert all(section.pitch_hz <= -8 for section in sections)
    assert all(cue["source"] == "meaning_preserving_conversational_rewrite" for cue in cues)


def test_conversational_storyboard_uses_section_boundaries_instead_of_old_cue_indexes() -> None:
    """Using the original cue indexes would change visuals midway through spoken thoughts."""
    module = _module()
    cues = tuple(
        module.TimelineCue(str(index), index * 2.0, index * 2.0 + 1.5)
        for index in range(18)
    )

    retimed = module.retime_storyboard(
        build_storyboard(),
        cues,
        duration_seconds=36.5,
        phase_end_cue_indexes=(1, 4, 7, 10, 12),
    )

    assert [phase["end_seconds"] for phase in retimed["phases"]] == [
        3.5,
        9.5,
        15.5,
        21.5,
        25.5,
        36.5,
    ]
