from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
from types import ModuleType

import pytest

from app.services import benchmark_2p5d_sample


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
    assert storyboard["ai_voice_disclosure"] == "AI配音"
    assert benchmark_2p5d_sample._watermark_text(storyboard) == (
        "日常观察 · 非诊断 · AI配音"
    )


def test_existing_storyboard_keeps_the_original_watermark() -> None:
    """The disclosure extension must not silently rewrite existing formal samples."""
    assert benchmark_2p5d_sample._watermark_text({}) == "日常观察 · 非诊断"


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

    if not (module.DEFAULT_OUTPUT / "word-alignment-v1.json").exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")
    receipt = module.validate_selected_sample(module.DEFAULT_OUTPUT)

    assert receipt["status"] == "ready_for_human_review"
    assert receipt["selected_blind_label"] == "试听-02"
    assert receipt["formal_sample_replaced"] is False
    assert receipt["distribution_capability_absent"] is True


def test_safe_artifact_rejects_a_directory_symlink_escape(tmp_path: Path) -> None:
    """Preview/render parents may not redirect validation outside the sample root."""
    module = _render_module()
    root = tmp_path / "pack"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "critical-frame-qa.png").write_bytes(b"not-a-real-preview")
    try:
        os.symlink(outside, root / "preview", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable on this Windows host")

    with pytest.raises(
        (module.SelectedSampleError, module.Qwen3Round3Error),
        match="reparse point|escapes",
    ):
        module._safe_artifact(root, "preview/critical-frame-qa.png", "preview")


@pytest.mark.skipif(os.name != "nt", reason="Windows junction regression")
def test_safe_artifact_rejects_a_windows_junction_escape(tmp_path: Path) -> None:
    """A junction must be rejected even though pathlib does not call it a symlink."""
    import subprocess

    module = _render_module()
    root = tmp_path / "pack"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "draft.mp4").write_bytes(b"not-a-real-video")
    junction = root / "render"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        pytest.skip("junction creation is unavailable on this host")
    try:
        with pytest.raises(
            (module.SelectedSampleError, module.Qwen3Round3Error),
            match="reparse point|escapes",
        ):
            module._safe_artifact(root, "render/draft.mp4", "render")
    finally:
        os.rmdir(junction)


def test_final_render_audio_is_the_approved_winner_when_present() -> None:
    """The submitted MP4 audio must correlate with the exact approved WAV."""
    module = _render_module()
    draft = module.DEFAULT_OUTPUT / "render" / "draft.mp4"
    source = module.DEFAULT_VOICE_PACK / "selected-02-fullscript.wav"
    if not draft.exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")

    match = module.verify_render_audio_match(draft, source)

    assert match["algorithm"] == "pcm-f32le-48k-mono-normalized-correlation-v1"
    assert match["correlation"] >= match["minimum_correlation"]
    assert match["duration_delta_seconds"] <= match["maximum_duration_delta_seconds"]


def test_final_render_matches_approved_hook_and_final_frames_when_present() -> None:
    """Encoded hook/final frames must match the approved asset, copy, and cue timing."""
    module = _render_module()
    draft = module.DEFAULT_OUTPUT / "render" / "draft.mp4"
    if not draft.exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")

    match = module.verify_render_visual_match(
        draft,
        module.DEFAULT_ASSET,
        module.build_selected_storyboard(module.build_selected_cues()),
        module.build_selected_cues(),
    )

    assert [frame["timestamp_seconds"] for frame in match["frames"]] == [0.5, 38.0]
    assert all(
        frame["correlation"] >= frame["minimum_correlation"]
        for frame in match["frames"]
    )


def test_wrong_render_audio_is_rejected() -> None:
    """A valid video container with another narration may not pass provenance."""
    module = _render_module()
    wrong_draft = (
        module.PROJECT_ROOT
        / "09_泛健康日更"
        / "work"
        / "benchmark-replica-v1"
        / "sample-004-2p5d-mature-male-conversational"
        / "render"
        / "draft.mp4"
    )
    source = module.DEFAULT_VOICE_PACK / "selected-02-fullscript.wav"
    if not wrong_draft.exists():
        pytest.skip("comparison sample is unavailable")

    with pytest.raises(module.SelectedSampleError, match="approved voice"):
        module.verify_render_audio_match(wrong_draft, source)


def _alignment_fixture(module: ModuleType) -> dict[str, object]:
    cues = module.build_selected_cues()
    words = [
        {
            "index": index,
            "start_seconds": cue["start_seconds"],
            "end_seconds": cue["end_seconds"],
            "text": cue["text"],
        }
        for index, cue in enumerate(cues)
    ]
    groups = [
        {
            "cue_sequence": cue["sequence"],
            "word_start_index": index,
            "word_end_index": index,
            "start_seconds": cue["start_seconds"],
            "end_seconds": cue["end_seconds"],
            "text": cue["text"],
        }
        for index, cue in enumerate(cues)
    ]
    return {
        "schema": "benchmark-qwen3-selected-word-alignment-v1",
        "source_mp3_sha256": module.SELECTED_MP3_SHA256,
        "model": {
            "id": module.ASR_MODEL_ID,
            "revision": module.ASR_MODEL_REVISION,
            "word_timestamps": True,
        },
        "runtime_versions": dict(module.APPROVED_ASR_RUNTIME_VERSIONS),
        "words": words,
        "cue_groups": groups,
    }


def test_word_alignment_trace_binds_every_cue_boundary() -> None:
    """Subtitle timings must be reproducible from a committed word-level trace."""
    module = _render_module()
    receipt = _alignment_fixture(module)

    validated = module.validate_word_alignment_receipt(
        receipt, module.build_selected_cues()
    )

    assert validated["word_count"] == 19
    assert validated["cue_count"] == 19


def test_word_alignment_trace_rejects_a_retimed_subtitle() -> None:
    """Changing a cue boundary without changing ASR words must fail closed."""
    module = _render_module()
    receipt = _alignment_fixture(module)
    changed = json.loads(json.dumps(receipt))
    changed["cue_groups"][0]["end_seconds"] = 1.2

    with pytest.raises(module.SelectedSampleError, match="alignment"):
        module.validate_word_alignment_receipt(changed, module.build_selected_cues())


def test_replaced_preview_and_rewritten_receipt_fail_immutable_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An attacker may not replace an artifact and simply rewrite its JSON hashes."""
    module = _render_module()
    if not (module.DEFAULT_OUTPUT / "word-alignment-v1.json").exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")
    copied = tmp_path / "sample-copy"
    shutil.copytree(module.DEFAULT_OUTPUT, copied)
    preview_path = copied / "preview" / "critical-frame-qa.png"
    preview_path.write_bytes(preview_path.read_bytes() + b"tampered")
    receipt_path = copied / "selected-voice-render-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    new_hash = module.sha256_file(preview_path)
    new_size = preview_path.stat().st_size
    receipt["preview"]["sha256"] = new_hash
    receipt["preview"]["bytes"] = new_size
    for artifact in receipt["artifacts"]:
        if artifact["path"] == "preview/critical-frame-qa.png":
            artifact["sha256"] = new_hash
            artifact["bytes"] = new_size
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "DEFAULT_OUTPUT", copied)

    with pytest.raises(module.SelectedSampleError, match="immutable"):
        module.validate_selected_sample(copied)


def test_visual_source_hash_is_revalidated_on_every_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid committed render may not hide a replaced source visual."""
    module = _render_module()
    if not (module.DEFAULT_OUTPUT / "word-alignment-v1.json").exists():
        pytest.skip("selected 2.5D sample has not been rendered yet")
    changed_asset = tmp_path / "changed-source.png"
    changed_asset.write_bytes(module.DEFAULT_ASSET.read_bytes() + b"tampered")
    monkeypatch.setattr(module, "DEFAULT_ASSET", changed_asset)

    with pytest.raises(benchmark_2p5d_sample.Sample2p5dError, match="SHA-256 mismatch"):
        module.validate_selected_sample(module.DEFAULT_OUTPUT)
