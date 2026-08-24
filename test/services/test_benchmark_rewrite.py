from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.benchmark_rewrite import (
    RewriteValidationError,
    build_rewrite_brief,
    validate_originality,
)
from app.services.benchmark_topic_catalog import BenchmarkTopic


def _topic(**changes: object) -> BenchmarkTopic:
    topic = BenchmarkTopic(
        title="体重突然上涨是否等于长胖",
        duration="00:46",
        duration_seconds=46,
        public_metric=128000,
        abstract_topic="短期体重变化的日常观察角度",
        source_label="公开账号页可见条目",
        observed_at=datetime(2026, 8, 24, tzinfo=timezone.utc),
        risk_flags=(),
    )
    return BenchmarkTopic(**({field: getattr(topic, field) for field in topic.__dataclass_fields__} | changes))


def _evidence() -> list[dict[str, str]]:
    return [
        {
            "title": "成年人日常体重波动的观察建议",
            "publisher": "公开卫生机构",
            "url": "https://example.test/weight-observation",
            "published_at": "2026-08-01",
        }
    ]


def _cards(**changes: object) -> dict[str, object]:
    cards: dict[str, object] = {
        "public_title": "体重变化，先看一周趋势",
        "items": [
            {"claim": "起床后在相近条件下记录一次体重。", "evidence_index": 0},
            {"claim": "把当天的睡眠时长一并记下。", "evidence_index": 0},
            {"claim": "留意前一天的饮食时间是否不同。", "evidence_index": 0},
            {"claim": "观察当天活动量有没有明显变化。", "evidence_index": 0},
            {"claim": "用同一种方式连续记录七天。", "evidence_index": 0},
            {"claim": "再比较这一周记录里的变化范围。", "evidence_index": 0},
        ],
        "target_duration_seconds": 50,
    }
    cards.update(changes)
    return cards


def test_build_requires_a_supported_card_count_and_one_claim_per_card() -> None:
    """Catches emitting a brief with too few cards or compound card payloads."""
    too_few = _cards(items=_cards()["items"][:5])
    compound = _cards(
        items=[
            {"claim": "先记录一次。", "evidence_index": 0, "second_claim": "再比较一次。"}
        ]
        * 6
    )

    with pytest.raises(RewriteValidationError, match="6到10"):
        build_rewrite_brief(_topic(), _evidence(), too_few)
    with pytest.raises(RewriteValidationError, match="单一主张"):
        build_rewrite_brief(_topic(), _evidence(), compound)


@pytest.mark.parametrize("duration", (34, 71))
def test_build_rejects_duration_outside_the_35_to_70_second_window(duration: int) -> None:
    """Catches accepting a rewrite that cannot fit the approved runtime window."""
    with pytest.raises(RewriteValidationError, match="35到70"):
        build_rewrite_brief(_topic(), _evidence(), _cards(target_duration_seconds=duration))


def test_build_requires_complete_traceable_evidence_for_every_card() -> None:
    """Catches public claims without complete source metadata or a valid source link."""
    missing_publisher = [{key: value for key, value in _evidence()[0].items() if key != "publisher"}]
    dangling_card = _cards(
        items=[{"claim": "相近条件下记录一次体重。", "evidence_index": 1}] * 6
    )

    with pytest.raises(RewriteValidationError, match="证据"):
        build_rewrite_brief(_topic(), missing_publisher, _cards())
    with pytest.raises(RewriteValidationError, match="证据索引"):
        build_rewrite_brief(_topic(), _evidence(), dangling_card)


def test_build_returns_an_immutable_public_brief_for_safe_inputs() -> None:
    """Catches dropping the approved runtime, evidence, or card count from a safe brief."""
    brief = build_rewrite_brief(_topic(), _evidence(), _cards())

    assert brief.public_title == "体重变化，先看一周趋势"
    assert brief.target_duration_seconds == 50
    assert len(brief.evidence) == 1
    assert len(brief.cards) == 6
    with pytest.raises(AttributeError):
        brief.public_title = "另一标题"  # type: ignore[misc]


def test_originality_rejects_normalized_benchmark_title_overlap() -> None:
    """Catches public titles that copy a benchmark title after Unicode/space normalization."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(public_title="  体重 突然 上涨 是否 等于 长胖  ")
    )

    receipt = validate_originality(brief, ["体重突然上涨是否等于长胖"])

    assert not receipt.approved
    assert "normalized_title_overlap" in receipt.reasons


def test_originality_rejects_long_common_substrings_in_public_copy() -> None:
    """Catches near-copying a distinctive long passage even when the title differs."""
    copied = "看这4个指标就够了，这4个指标的变化"
    brief = build_rewrite_brief(
        _topic(),
        _evidence(),
        _cards(items=[{"claim": copied, "evidence_index": 0}] * 6),
    )

    receipt = validate_originality(brief, [f"今天就聊聊{copied}，再说其他观察"])

    assert not receipt.approved
    assert "long_common_substring" in receipt.reasons


@pytest.mark.parametrize("unsafe_copy", ("不要自行停药。", "这就能诊断问题。", "保证马上有效。"))
def test_build_rejects_medication_diagnosis_and_guaranteed_result_copy(
    unsafe_copy: str,
) -> None:
    """Catches prohibited medical, diagnosis, and guaranteed-result public claims."""
    with pytest.raises(RewriteValidationError, match="禁止公开"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[{"claim": unsafe_copy, "evidence_index": 0}] * 6)
        )


def test_build_rejects_the_benchmark_account_name_from_all_public_output() -> None:
    """Catches leaking the observed benchmark account name into public rewrite copy."""
    with pytest.raises(RewriteValidationError, match="基准账号名"):
        build_rewrite_brief(_topic(), _evidence(), _cards(public_title="心上解忧铺减脂观的观察法"))
