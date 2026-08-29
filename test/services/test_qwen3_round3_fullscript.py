from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import ModuleType

import pytest


EXPECTED_FULLSCRIPT = (
    "你是不是也有过这种时候？中午饭刚吃完，眼皮就开始打架。很多人第一反应就是："
    "是不是这顿饭吃错了？先别急，真不一定。昨晚没睡踏实，上午又一直坐着，人到了中午，"
    "本来就容易没精神。所以，先别急着给自己下结论。连续记上三天：昨晚睡得怎么样，"
    "吃了什么，上午动没动。把这几件事放在一起看，通常更容易找到线索。"
    "如果白天总是犯困、原因不清楚，或者已经影响生活，最好咨询医生或医疗专业人员。"
)


def _render_module() -> ModuleType:
    script = (
        Path(__file__).resolve().parents[2]
        / "09_泛健康日更"
        / "scripts"
        / "render_qwen3_round3_fullscript.py"
    )
    spec = importlib.util.spec_from_file_location(
        "render_qwen3_round3_fullscript", script
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_round3_uses_the_approved_conversational_fullscript() -> None:
    """A renderer regression must not silently restore the old copywriting script."""
    module = _render_module()

    assert module.FULLSCRIPT_TEXT == EXPECTED_FULLSCRIPT


def test_round3_resolves_blind_winner_02_to_original_voice_design() -> None:
    """The chosen blind label must resolve by file hash, not by a trusted label claim."""
    module = _render_module()

    selected = module.resolve_selected_candidate(module.ROUND2_ROOT)

    assert selected["blind_label"] == "试听-02"
    assert selected["candidate_id"] == "candidate-c"
    assert selected["generation_method"] == "generate_voice_design"
    assert selected["voice_design_is_original"] is True
    assert selected["reference_audio_used"] is False


def test_round3_rejects_a_redirected_blind_filename(tmp_path: Path) -> None:
    """JSON may not redirect label 02 away from the file the user actually heard."""
    module = _render_module()
    copied = tmp_path / "round2"
    shutil.copytree(module.ROUND2_ROOT, copied)
    delivery = copied / "blind-delivery"
    heard_02 = delivery / "试听-02.mp3"
    heard_03 = delivery / "试听-03.mp3"
    bytes_02, bytes_03 = heard_02.read_bytes(), heard_03.read_bytes()
    heard_02.write_bytes(bytes_03)
    heard_03.write_bytes(bytes_02)
    hashes_path = delivery / "hashes-v1.json"
    hashes = json.loads(hashes_path.read_text(encoding="utf-8"))
    selected = next(
        item for item in hashes["playbacks"] if item["blind_label"] == "试听-02"
    )
    selected["file"] = "试听-03.mp3"
    hashes_path.write_text(
        json.dumps(hashes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round3Error, match="canonical blind file"):
        module.resolve_selected_candidate(copied)


def test_round3_refuses_output_or_model_location_escape(tmp_path: Path) -> None:
    """Full-script generation must not write outside its isolated final directory."""
    module = _render_module()

    with pytest.raises(module.Qwen3Round3Error, match="only permitted output"):
        module.require_generation_locations(
            output=tmp_path / "escape", model_root=module.MODEL_ROOT
        )
    with pytest.raises(module.Qwen3Round3Error, match="models and caches"):
        module.require_generation_locations(
            output=module.DEFAULT_OUTPUT, model_root=tmp_path / "models"
        )


@pytest.mark.skipif(os.name != "nt", reason="Windows junction regression")
def test_round3_rejects_windows_junctions(tmp_path: Path) -> None:
    """A junction may not make an approved path resolve to an unapproved directory."""
    module = _render_module()
    target = tmp_path / "real"
    junction = tmp_path / "junction"
    target.mkdir()
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(target)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip("cannot create a junction in this test environment")
    try:
        with pytest.raises(module.Qwen3Round3Error, match="reparse point"):
            module.reject_reparse_points(junction, "test junction")
    finally:
        junction.rmdir()


def test_round3_staging_rolls_back_after_a_failed_build(tmp_path: Path) -> None:
    """A model failure must not leave a final-looking directory that blocks retry."""
    module = _render_module()
    final = tmp_path / "fullscript"

    def fail(staging: Path) -> None:
        (staging / "partial.txt").write_text("partial", encoding="utf-8")
        raise RuntimeError("simulated model failure")

    with pytest.raises(RuntimeError, match="simulated model failure"):
        module.run_staged_build(final, fail)

    assert not final.exists()
    assert not list(tmp_path.glob(".fullscript.staging-*"))


def test_round3_caps_voice_tokens_to_prevent_runaway_generation() -> None:
    """The model call must not be allowed to synthesize an implausibly long monologue."""
    module = _render_module()

    assert module.generation_options() == {
        "do_sample": True,
        "top_p": 0.9,
        "temperature": 0.7,
        "max_new_tokens": 1024,
    }


def test_round3_asr_receipt_accepts_punctuation_only_differences() -> None:
    """ASR may vary punctuation while still proving the same spoken characters."""
    module = _render_module()
    recognized = module.FULLSCRIPT_TEXT.replace("？", ",").replace("：", ",")

    receipt = module.build_asr_receipt(
        audio_sha256="a" * 64,
        recognized_text=recognized,
        segments=[{"start_seconds": 0.0, "end_seconds": 39.28, "text": recognized}],
    )

    assert receipt["status"] == "auxiliary_text_completeness_check_passed"
    assert receipt["text_match"] is True


def test_round3_asr_receipt_marks_a_content_mismatch() -> None:
    """An ASR omission must never be recorded as a successful completeness check."""
    module = _render_module()

    receipt = module.build_asr_receipt(
        audio_sha256="b" * 64,
        recognized_text="你是不是也有过这种时候",
        segments=[
            {
                "start_seconds": 0.0,
                "end_seconds": 2.0,
                "text": "你是不是也有过这种时候",
            }
        ],
    )

    assert receipt["status"] == "auxiliary_text_completeness_check_failed"
    assert receipt["text_match"] is False


def test_round3_rejects_asr_snapshot_link_outside_approved_repo(
    tmp_path: Path,
) -> None:
    """A Hugging Face snapshot link may target blobs, but only in its own repo."""
    module = _render_module()
    repo = tmp_path / "models--Systran--faster-whisper-small"
    snapshot = repo / "snapshots" / "revision"
    snapshot.mkdir(parents=True)
    outside = tmp_path / "outside-model.bin"
    outside.write_bytes(b"unapproved model")
    link = snapshot / "model.bin"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("cannot create a file symlink in this test environment")

    with pytest.raises(module.Qwen3Round3Error, match="outside approved ASR model root"):
        module.asr_model_file_receipts(
            repo_root=repo,
            snapshot_root=snapshot,
            expected_files={"model.bin": module.sha256_file(outside)},
        )


@pytest.mark.skipif(os.name != "nt", reason="Windows junction regression")
def test_round3_rejects_asr_model_repo_junction(tmp_path: Path) -> None:
    """The approved ASR repository itself may not be redirected by a junction."""
    module = _render_module()
    real_repo = tmp_path / "real-repo"
    snapshot = real_repo / "snapshots" / "revision"
    snapshot.mkdir(parents=True)
    model = snapshot / "model.bin"
    model.write_bytes(b"model")
    junction = tmp_path / "models--Systran--faster-whisper-small"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(real_repo)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip("cannot create a junction in this test environment")
    try:
        with pytest.raises(module.Qwen3Round3Error, match="reparse point"):
            module.asr_model_file_receipts(
                repo_root=junction,
                snapshot_root=junction / "snapshots" / "revision",
                expected_files={"model.bin": module.sha256_file(model)},
            )
    finally:
        junction.rmdir()


def test_round3_reads_and_rejects_unapproved_asr_runtime_versions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ASR provenance must come from installed packages, not hard-coded claims."""
    module = _render_module()
    installed = {"faster-whisper": "9.9.9", "ctranslate2": "4.7.1"}
    monkeypatch.setattr(module, "package_version", installed.__getitem__)

    with pytest.raises(module.Qwen3Round3Error, match="runtime version changed"):
        module.current_asr_runtime_versions()


def test_round3_asr_receipt_records_both_approved_runtime_versions() -> None:
    """The committed ASR receipt must bind both the wrapper and inference runtime."""
    module = _render_module()

    receipt = module.build_asr_receipt(
        audio_sha256="c" * 64,
        recognized_text=module.FULLSCRIPT_TEXT,
        segments=[
            {
                "start_seconds": 0.0,
                "end_seconds": 39.28,
                "text": module.FULLSCRIPT_TEXT,
            }
        ],
    )

    assert receipt["model"]["faster_whisper_version"] == "1.1.0"
    assert receipt["model"]["ctranslate2_version"] == "4.7.1"


def test_round3_selected_fullscript_pack_is_currently_valid() -> None:
    """Once generated, the committed full-script pack must remain independently verifiable."""
    module = _render_module()

    if not module.DEFAULT_OUTPUT.exists():
        pytest.skip("round-three pack has not been generated yet")
    receipt = module.validate_fullscript_pack(module.DEFAULT_OUTPUT)

    assert receipt["status"] == "ready_for_human_review"
    assert receipt["selected_blind_label"] == "试听-02"
    assert receipt["formal_sample_replaced"] is False
    assert receipt["asr_text_match"] is True


def test_round3_rejects_contradictory_manifest_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Self-consistent audio hashes may not hide contradictory selection or QA claims."""
    module = _render_module()
    copied = tmp_path / "qwen3-round3-fullscript"
    shutil.copytree(module.DEFAULT_OUTPUT, copied)
    monkeypatch.setattr(module, "DEFAULT_OUTPUT", copied)
    manifest_path = copied / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["selection"]["candidate_id"] = "candidate-a"
    manifest["disclosure"]["ai_generated_voice"] = False
    manifest["audio"]["mp3_media"]["bit_rate"] = 1
    manifest["audio"]["normalization"]["measured_integrated_loudness_lufs"] = 99
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round3Error, match="manifest selection|disclosure|media"):
        module.validate_fullscript_pack(copied)


def test_round3_rejects_a_false_ai_disclosure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest may not relabel the synthesized narration as non-AI audio."""
    module = _render_module()
    copied = tmp_path / "qwen3-round3-fullscript"
    shutil.copytree(module.DEFAULT_OUTPUT, copied)
    monkeypatch.setattr(module, "DEFAULT_OUTPUT", copied)
    manifest_path = copied / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["disclosure"]["ai_generated_voice"] = False
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round3Error, match="AI disclosure"):
        module.validate_fullscript_pack(copied)


def test_round3_rejects_forged_media_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recorded bitrate and loudness must remain bound to fresh media inspection."""
    module = _render_module()
    copied = tmp_path / "qwen3-round3-fullscript"
    shutil.copytree(module.DEFAULT_OUTPUT, copied)
    monkeypatch.setattr(module, "DEFAULT_OUTPUT", copied)
    manifest_path = copied / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["audio"]["mp3_media"]["bit_rate"] = 1
    manifest["audio"]["normalization"]["measured_integrated_loudness_lufs"] = 99
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round3Error, match="media inspection|normalization"):
        module.validate_fullscript_pack(copied)


def test_round3_rejects_a_tampered_asr_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An auxiliary ASR receipt cannot claim a match after its transcript is altered."""
    module = _render_module()
    copied = tmp_path / "qwen3-round3-fullscript"
    shutil.copytree(module.DEFAULT_OUTPUT, copied)
    monkeypatch.setattr(module, "DEFAULT_OUTPUT", copied)
    asr_path = copied / "asr-receipt-v1.json"
    asr = json.loads(asr_path.read_text(encoding="utf-8"))
    asr["recognized_text"] = "你是不是也有过这种时候"
    asr_path.write_text(
        json.dumps(asr, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest_path = copied / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["text_qa"]["sha256"] = module.sha256_file(asr_path)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round3Error, match="ASR receipt"):
        module.validate_fullscript_pack(copied)
