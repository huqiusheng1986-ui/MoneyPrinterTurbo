from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


def _render_module() -> ModuleType:
    script = (
        Path(__file__).resolve().parents[2]
        / "09_泛健康日更"
        / "scripts"
        / "render_qwen3_selected_2p5d_sample.py"
    )
    spec = importlib.util.spec_from_file_location(
        "render_qwen3_selected_2p5d_sample", script
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_selected_sample_cues_cover_the_approved_script_without_long_lines() -> None:
    """Subtitle grouping may add gaps, but may not omit or rewrite approved speech."""
    module = _render_module()

    cues = module.build_selected_cues()

    assert len(cues) == 19
    assert max(len(str(cue["text"])) for cue in cues) <= 18
    assert module.normalize_spoken_text(
        "".join(str(cue["text"]) for cue in cues)
    ) == module.normalize_spoken_text(module.FULLSCRIPT_TEXT)
    assert cues[0]["start_seconds"] == 0.0
    assert cues[-1]["end_seconds"] == 39.1


def test_selected_sample_storyboard_follows_real_voice_boundaries() -> None:
    """Visual phases must be retimed to the selected voice, not the old 54s audition."""
    module = _render_module()

    storyboard = module.build_selected_storyboard(module.build_selected_cues())

    assert storyboard["duration_seconds"] == module.SELECTED_DURATION_SECONDS
    assert [phase["end_seconds"] for phase in storyboard["phases"]] == [
        4.78,
        11.6,
        13.84,
        18.3,
        26.76,
        module.SELECTED_DURATION_SECONDS,
    ]
    assert storyboard["safety_footer_lines"] == [
        "若白天困倦持续、原因不明或影响生活，",
        "请咨询医生或医疗专业人员。",
    ]


def test_selected_sample_locations_are_fixed_and_isolated(tmp_path: Path) -> None:
    """A CLI argument may not redirect reads or writes outside approved project paths."""
    module = _render_module()

    with pytest.raises(module.SelectedSampleError, match="selected voice pack"):
        module.require_selected_locations(
            voice_pack=tmp_path / "voice",
            asset=module.DEFAULT_ASSET,
            output=module.DEFAULT_OUTPUT,
        )
    with pytest.raises(module.SelectedSampleError, match="visual asset"):
        module.require_selected_locations(
            voice_pack=module.DEFAULT_VOICE_PACK,
            asset=tmp_path / "asset.png",
            output=module.DEFAULT_OUTPUT,
        )
    with pytest.raises(module.SelectedSampleError, match="sample output"):
        module.require_selected_locations(
            voice_pack=module.DEFAULT_VOICE_PACK,
            asset=module.DEFAULT_ASSET,
            output=tmp_path / "output",
        )


def test_selected_source_is_bound_to_the_human_approved_winner() -> None:
    """The video input must be the exact full-script asset selected by the user."""
    module = _render_module()

    source = module.validate_selected_source(module.DEFAULT_VOICE_PACK)

    assert source["selected_blind_label"] == "试听-02"
    assert source["wav_sha256"] == (
        "73d7ff6c56f8f7550420bd1c57da64a914df88c7ffdac0ab1cb2e4007ec85f75"
    )
    assert source["mp3_sha256"] == (
        "3144508242f92072eb3565a2a0e900bfbd3dc2d8a12da6adbb2a806d4a3fc436"
    )
    assert source["formal_sample_replaced"] is False


def test_selected_sample_evidence_uses_current_primary_health_sources() -> None:
    """The review pack must carry current official support for its limited claims."""
    module = _render_module()

    evidence = module.build_evidence_receipt()
    module.assert_no_publish_contract(evidence)

    assert evidence["accessed_on"] == "2026-08-29"
    assert [item["organization"] for item in evidence["sources"]] == ["NHS", "CDC"]
    assert evidence["sources"][0]["url"] == (
        "https://www.nhs.uk/symptoms/tiredness-and-fatigue/"
    )
    assert evidence["sources"][1]["url"] == (
        "https://www.cdc.gov/sleep/about/index.html"
    )
    assert evidence["claim_boundary"] == (
        "只支持睡眠、活动与持续困倦需要专业评估的日常健康背景；"
        "不证明某顿饭是原因，也不用于诊断。"
    )


def test_selected_sample_pack_is_valid_when_present() -> None:
    """The rendered review sample must remain tamper-evident and independently verifiable."""
    module = _render_module()

    if not module.DEFAULT_OUTPUT.exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")
    receipt = module.validate_selected_sample(module.DEFAULT_OUTPUT)

    assert receipt["status"] == "ready_for_human_review"
    assert receipt["selected_blind_label"] == "试听-02"
    assert receipt["formal_sample_replaced"] is False
    assert receipt["distribution_capability_absent"] is True
