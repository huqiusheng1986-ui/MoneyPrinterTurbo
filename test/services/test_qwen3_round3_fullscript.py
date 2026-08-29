from __future__ import annotations

import importlib.util
from pathlib import Path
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


def test_round3_caps_voice_tokens_to_prevent_runaway_generation() -> None:
    """The model call must not be allowed to synthesize an implausibly long monologue."""
    module = _render_module()

    assert module.generation_options() == {
        "do_sample": True,
        "top_p": 0.9,
        "temperature": 0.7,
        "max_new_tokens": 1024,
    }


def test_round3_selected_fullscript_pack_is_currently_valid() -> None:
    """Once generated, the committed full-script pack must remain independently verifiable."""
    module = _render_module()

    if not module.DEFAULT_OUTPUT.exists():
        pytest.skip("round-three pack has not been generated yet")
    receipt = module.validate_fullscript_pack(module.DEFAULT_OUTPUT)

    assert receipt["status"] == "ready_for_human_review"
    assert receipt["selected_blind_label"] == "试听-02"
    assert receipt["formal_sample_replaced"] is False
