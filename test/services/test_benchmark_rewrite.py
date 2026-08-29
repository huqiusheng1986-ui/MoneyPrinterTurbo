from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pytest

from app.services.benchmark_rewrite import (
    RewriteValidationError,
    build_rewrite_brief,
    compute_review_subject_sha256,
    validate_originality,
)
from app.services.benchmark_topic_catalog import BenchmarkTopic, classify_benchmark_risk


PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
    return BenchmarkTopic(
        **(
            {field: getattr(topic, field) for field in topic.__dataclass_fields__}
            | changes
        )
    )


def _evidence() -> list[dict[str, str]]:
    snapshot = (
        "成年人日常体重可能出现短期波动；在相近条件下连续记录有助于观察个人趋势。"
    )
    return [
        {
            "title": "成年人日常体重波动的观察建议",
            "publisher": "公开卫生机构",
            "url": "https://www.who.int/publications/weight-observation",
            "published_at": "2026-08-01",
            "source_snapshot": snapshot,
            "source_snapshot_hash": hashlib.sha256(
                snapshot.encode("utf-8")
            ).hexdigest(),
            "verification_status": "verified",
            "checked_by": "reviewer-001",
            "checked_at": "2026-08-24T08:00:00+00:00",
            "supporting_passages": ["在相近条件下连续记录有助于观察个人趋势。"],
            "human_medical_review_required": True,
            "medical_review_status": "pending",
            "medical_review_receipt": None,
            "source_kind": "independent_authority",
        }
    ]


def _cards(**changes: object) -> dict[str, object]:
    cards: dict[str, object] = {
        "public_title": "体重变化，先看一周趋势",
        "items": [
            {
                "claim": "起床后在相近条件下记录一次体重。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
            {
                "claim": "把当天的睡眠时长一并记下。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
            {
                "claim": "留意前一天的饮食时间是否不同。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
            {
                "claim": "观察当天活动量有没有明显变化。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
            {
                "claim": "用同一种方式连续记录七天。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
            {
                "claim": "再比较这一周记录里的变化范围。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
            },
        ],
        "target_duration_seconds": 50,
    }
    cards.update(changes)
    return cards


def _bound_card(claim: str, evidence_index: int = 0) -> dict[str, object]:
    return {
        "claim": claim,
        "evidence_index": evidence_index,
        "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
    }


def test_build_requires_a_supported_card_count_and_one_claim_per_card() -> None:
    """Catches emitting a brief with too few cards or compound card payloads."""
    too_few = _cards(items=_cards()["items"][:5])
    compound = _cards(
        items=[
            {
                "claim": "先记录一次。",
                "evidence_index": 0,
                "supporting_passage": "在相近条件下连续记录有助于观察个人趋势。",
                "second_claim": "再比较一次。",
            }
        ]
        * 6
    )

    with pytest.raises(RewriteValidationError, match="6到10"):
        build_rewrite_brief(_topic(), _evidence(), too_few)
    with pytest.raises(RewriteValidationError, match="单一主张"):
        build_rewrite_brief(_topic(), _evidence(), compound)


@pytest.mark.parametrize("duration", (34, 71))
def test_build_rejects_duration_outside_the_35_to_70_second_window(
    duration: int,
) -> None:
    """Catches accepting a rewrite that cannot fit the approved runtime window."""
    with pytest.raises(RewriteValidationError, match="35到70"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(target_duration_seconds=duration)
        )


def test_build_requires_complete_traceable_evidence_for_every_card() -> None:
    """Catches public claims without complete source metadata or a valid source link."""
    missing_publisher = [
        {key: value for key, value in _evidence()[0].items() if key != "publisher"}
    ]
    dangling_card = _cards(items=[_bound_card("相近条件下记录一次体重。", 1)] * 6)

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
    assert brief.evidence[0].medical_review_status == "pending"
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


def test_originality_canonicalizes_punctuation_zero_width_and_compatibility_forms() -> (
    None
):
    """Catches a copied title hidden by Chinese/ASCII punctuation, U+200B, or full-width text."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(public_title="体重，变化!先\u200b看？Ｆｏｏ")
    )

    receipt = validate_originality(brief, ["体重变化先看foo"])

    assert not receipt.approved
    assert "normalized_title_overlap" in receipt.reasons


def test_originality_canonicalizes_default_ignorable_combining_characters() -> None:
    """Catches title-copy bypasses that use a non-format default-ignorable character."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(public_title="体重变\u034f化先看一周趋势")
    )

    receipt = validate_originality(brief, ["体重变化先看一周趋势"])

    assert not receipt.approved
    assert "normalized_title_overlap" in receipt.reasons


def test_originality_canonicalizes_default_ignorable_hangul_filler() -> None:
    """Catches copied titles that hide text with a non-format default-ignorable filler."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(public_title="体重变\u115f化先看一周趋势")
    )

    receipt = validate_originality(brief, ["体重变化先看一周趋势"])

    assert not receipt.approved
    assert "normalized_title_overlap" in receipt.reasons


def test_originality_rejects_long_common_substrings_in_public_copy() -> None:
    """Catches near-copying a distinctive long passage even when the title differs."""
    copied = "看这4个指标就够了这4个指标的变化"
    brief = build_rewrite_brief(
        _topic(),
        _evidence(),
        _cards(items=[_bound_card(copied)] * 6),
    )

    receipt = validate_originality(brief, [f"今天就聊聊{copied}，再说其他观察"])

    assert not receipt.approved
    assert "long_common_substring" in receipt.reasons


def test_originality_receipt_is_independently_auditable() -> None:
    """The decision must disclose exact inputs, normalization and thresholds."""
    brief = build_rewrite_brief(_topic(), _evidence(), _cards())
    comparison = "另一条公开比较文本"

    receipt = validate_originality(brief, [comparison])

    assert len(receipt.canonical_rewrite_brief_sha256) == 64
    assert receipt.normalized_comparison_text_sha256s == (
        hashlib.sha256(comparison.encode("utf-8")).hexdigest(),
    )
    assert receipt.algorithm == (
        "unicode-nfkc-casefold-longest-common-substring+"
        "normalized-12-codepoint-sha256-intersection"
    )
    assert receipt.algorithm_version == "2"
    assert receipt.normalized_title_overlap_threshold == "exact"
    assert receipt.long_common_substring_threshold == 12
    assert receipt.source_fingerprint_count == 0
    assert receipt.source_fingerprint_set_sha256 == hashlib.sha256(b"").hexdigest()
    assert receipt.matched_source_fingerprint_sha256s == ()


def test_originality_rejects_a_public_12gram_intersection_without_leaking_source() -> (
    None
):
    """Ignoring source gram intersections would approve copied description substrings."""
    source_text = "abcdefghijkl"
    matching_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
    brief = build_rewrite_brief(
        _topic(),
        _evidence(),
        _cards(items=[_bound_card(source_text)] * 6),
    )

    receipt = validate_originality(
        brief,
        ["无关的公开标题"],
        normalized_source_12gram_sha256s=(matching_sha256,),
    )

    assert not receipt.approved
    assert "normalized_source_12gram_overlap" in receipt.reasons
    assert receipt.source_fingerprint_count == 1
    assert receipt.matched_source_fingerprint_sha256s == (matching_sha256,)
    assert source_text not in repr(receipt)


@pytest.mark.parametrize(
    "unsafe_copy", ("不要自行停药。", "这就能诊断问题。", "保证马上有效。")
)
def test_build_rejects_medication_diagnosis_and_guaranteed_result_copy(
    unsafe_copy: str,
) -> None:
    """Catches prohibited medical, diagnosis, and guaranteed-result public claims."""
    with pytest.raises(RewriteValidationError, match="禁止公开"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card(unsafe_copy)] * 6)
        )


def test_build_rejects_the_benchmark_account_name_from_all_public_output() -> None:
    """Catches leaking the observed benchmark account name into public rewrite copy."""
    with pytest.raises(RewriteValidationError, match="基准账号名"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(public_title="心上解忧铺减脂观的观察法")
        )


@pytest.mark.parametrize(
    ("public_title", "message"),
    (("不要停 药。", "禁止公开"), ("心上 解忧铺减脂观的观察法", "基准账号名")),
)
def test_build_canonicalizes_safety_terms_before_rejecting_public_copy(
    public_title: str, message: str
) -> None:
    """Catches bypassing public safety terms by inserting separators or invisible text."""
    with pytest.raises(RewriteValidationError, match=message):
        build_rewrite_brief(_topic(), _evidence(), _cards(public_title=public_title))


@pytest.mark.parametrize(
    ("public_title", "message"),
    (
        ("不要停\t药。", "禁止公开"),
        ("心上\t解忧铺减脂观的观察法", "基准账号名"),
    ),
)
def test_build_canonicalizes_tabs_in_public_safety_checks(
    public_title: str, message: str
) -> None:
    """Catches tab-separated medical terms and account identities bypassing the gate."""
    with pytest.raises(RewriteValidationError, match=message):
        build_rewrite_brief(_topic(), _evidence(), _cards(public_title=public_title))


def test_build_recomputes_benchmark_medical_risk_instead_of_trusting_caller_flags() -> (
    None
):
    """Catches a caller clearing risk_flags on an otherwise red-risk benchmark topic."""
    forged_safe_topic = _topic(
        title="保证治愈并停药", abstract_topic="日常观察", risk_flags=()
    )

    assert classify_benchmark_risk(
        forged_safe_topic.title, forged_safe_topic.abstract_topic
    )
    with pytest.raises(RewriteValidationError, match="带风险标记"):
        build_rewrite_brief(forged_safe_topic, _evidence(), _cards())


def test_shared_risk_classifier_canonicalizes_medication_actions_without_flagging_lifestyle_copy() -> (
    None
):
    """Catches zero-width medication bypasses or classifying ordinary records as medical risk."""
    assert classify_benchmark_risk("不要停\u200b药", "日常观察") == (
        "medical_red_risk",
    )
    assert classify_benchmark_risk("每天检查一次记录是否完整", "生活习惯观察") == ()


@pytest.mark.parametrize("term", ("吃药", "停药", "用药", "服药", "药物"))
def test_shared_medication_vocabulary_blocks_every_public_and_topic_variant(
    term: str,
) -> None:
    """Catches classifier and public gate drifting on medication vocabulary."""
    assert classify_benchmark_risk(f"不要{term}", "日常观察")
    with pytest.raises(RewriteValidationError, match="禁止公开"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card(f"不要{term}。 ")] * 6)
        )


def test_evidence_receipt_is_immutable_and_requires_independent_provenance() -> None:
    """Catches mutable review receipts or a benchmark-derived source label."""
    pending = build_rewrite_brief(_topic(), _evidence(), _cards())
    evidence = _evidence()
    evidence[0]["medical_review_status"] = "approved"
    evidence[0]["medical_review_receipt"] = {
        "receipt_id": "R-1",
        "reviewer": "doctor-1",
        "reviewed_at": "2026-08-24T09:00:00+00:00",
        "review_subject_sha256": compute_review_subject_sha256(pending),
    }
    brief = build_rewrite_brief(_topic(), evidence, _cards())
    with pytest.raises(AttributeError):
        brief.evidence[0].medical_review_receipt.receipt_id = "changed"  # type: ignore[union-attr,misc]
    benchmark_source = _evidence()
    benchmark_source[0]["source_kind"] = "benchmark_account"
    with pytest.raises(RewriteValidationError, match="独立"):
        build_rewrite_brief(_topic(), benchmark_source, _cards())


def test_approved_medical_receipt_must_bind_the_exact_review_subject() -> None:
    """A stale or reusable medical approval must not authorize another brief."""
    pending = build_rewrite_brief(_topic(), _evidence(), _cards())
    subject_sha256 = compute_review_subject_sha256(pending)
    approved_evidence = _evidence()
    approved_evidence[0]["medical_review_status"] = "approved"
    approved_evidence[0]["medical_review_receipt"] = {
        "receipt_id": "SYNTHETIC-TEST-ONLY",
        "reviewer": "synthetic-human-review-fixture",
        "reviewed_at": "2026-08-24T09:00:00+00:00",
        "review_subject_sha256": subject_sha256,
    }

    approved = build_rewrite_brief(_topic(), approved_evidence, _cards())

    assert approved.evidence[0].medical_review_receipt is not None
    assert (
        approved.evidence[0].medical_review_receipt.review_subject_sha256
        == subject_sha256
    )
    stale_evidence = _evidence()
    stale_evidence[0]["medical_review_status"] = "approved"
    stale_evidence[0]["medical_review_receipt"] = {
        **approved_evidence[0]["medical_review_receipt"],
        "review_subject_sha256": "0" * 64,
    }
    with pytest.raises(RewriteValidationError, match="审阅主体"):
        build_rewrite_brief(_topic(), stale_evidence, _cards())


def test_medical_review_receipt_accepts_exact_pending_upgrade_anchors() -> None:
    """Upgrade approval carries the two external hashes of the reviewed pending state."""
    pending = build_rewrite_brief(_topic(), _evidence(), _cards())
    evidence = _evidence()
    evidence[0]["medical_review_status"] = "approved"
    evidence[0]["medical_review_receipt"] = {
        "receipt_id": "SYNTHETIC-UPGRADE-TEST-ONLY",
        "reviewer": "synthetic-human-review-fixture",
        "reviewed_at": "2026-08-24T09:00:00+00:00",
        "review_subject_sha256": compute_review_subject_sha256(pending),
        "prior_pending_request_sha256": "1" * 64,
        "prior_pending_review_pack_sha256": "2" * 64,
    }

    approved = build_rewrite_brief(_topic(), evidence, _cards())
    receipt = approved.evidence[0].medical_review_receipt

    assert receipt is not None
    assert receipt.prior_pending_request_sha256 == "1" * 64
    assert receipt.prior_pending_review_pack_sha256 == "2" * 64


def test_fresh_medical_approval_explicitly_has_no_pending_upgrade_anchors() -> None:
    """The existing four-field receipt remains the exact fresh-approval schema."""
    pending = build_rewrite_brief(_topic(), _evidence(), _cards())
    evidence = _evidence()
    evidence[0]["medical_review_status"] = "approved"
    evidence[0]["medical_review_receipt"] = {
        "receipt_id": "SYNTHETIC-FRESH-TEST-ONLY",
        "reviewer": "synthetic-human-review-fixture",
        "reviewed_at": "2026-08-24T09:00:00+00:00",
        "review_subject_sha256": compute_review_subject_sha256(pending),
    }

    approved = build_rewrite_brief(_topic(), evidence, _cards())
    receipt = approved.evidence[0].medical_review_receipt

    assert receipt is not None
    assert receipt.prior_pending_request_sha256 is None
    assert receipt.prior_pending_review_pack_sha256 is None


@pytest.mark.parametrize(
    "missing_field",
    ("prior_pending_request_sha256", "prior_pending_review_pack_sha256"),
)
def test_pending_upgrade_anchor_fields_are_an_exact_pair(missing_field: str) -> None:
    """A partial upgrade anchor cannot be interpreted as fresh or upgrade approval."""
    pending = build_rewrite_brief(_topic(), _evidence(), _cards())
    evidence = _evidence()
    receipt = {
        "receipt_id": "SYNTHETIC-UPGRADE-TEST-ONLY",
        "reviewer": "synthetic-human-review-fixture",
        "reviewed_at": "2026-08-24T09:00:00+00:00",
        "review_subject_sha256": compute_review_subject_sha256(pending),
        "prior_pending_request_sha256": "1" * 64,
        "prior_pending_review_pack_sha256": "2" * 64,
    }
    receipt.pop(missing_field)
    evidence[0]["medical_review_status"] = "approved"
    evidence[0]["medical_review_receipt"] = receipt

    with pytest.raises(RewriteValidationError, match="回执"):
        build_rewrite_brief(_topic(), evidence, _cards())


def test_fresh_and_pending_upgrade_review_templates_are_schema_separated() -> None:
    """Reviewers receive distinct four- and six-field receipt templates."""
    template_dir = PROJECT_ROOT / "09_泛健康日更" / "templates"
    fresh = json.loads(
        (template_dir / "benchmark-medical-review-receipt.template.json").read_text(
            encoding="utf-8"
        )
    )
    upgrade = json.loads(
        (
            template_dir / "benchmark-medical-review-upgrade-receipt.template.json"
        ).read_text(encoding="utf-8")
    )
    base_fields = {
        "receipt_id",
        "reviewer",
        "reviewed_at",
        "review_subject_sha256",
    }

    assert set(fresh) == base_fields
    assert set(upgrade) == base_fields | {
        "prior_pending_request_sha256",
        "prior_pending_review_pack_sha256",
    }


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("url", "https://example.test/weight-observation", "占位"),
        ("url", "https://sub.example.test/weight-observation", "占位"),
        ("source_snapshot_hash", "0" * 64, "哈希"),
        ("verification_status", "pending", "核验状态"),
        ("checked_by", "", "核验人"),
        ("checked_at", "2999-01-01T00:00:00+00:00", "晚于"),
    ),
)
def test_build_rejects_evidence_that_cannot_be_verified_offline(
    field: str, value: str, message: str
) -> None:
    """Catches placeholder, unhashed, unverified, anonymous, or future-dated evidence."""
    evidence = _evidence()
    evidence[0][field] = value

    with pytest.raises(RewriteValidationError, match=message):
        build_rewrite_brief(_topic(), evidence, _cards())


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("published_at", "2999-01-01", "晚于"),
        ("human_medical_review_required", False, "医学复核"),
        ("medical_review_status", "approved", "医学复核"),
    ),
)
def test_build_requires_pending_human_medical_review_and_nonfuture_sources(
    field: str, value: object, message: str
) -> None:
    """Catches future source dates or claiming approval without a human review receipt."""
    evidence = _evidence()
    evidence[0][field] = value  # type: ignore[assignment]

    with pytest.raises(RewriteValidationError, match=message):
        build_rewrite_brief(_topic(), evidence, _cards())


def test_build_caps_and_keeps_evidence_distinct_from_benchmark_copy() -> None:
    """Catches oversized snapshots or retaining a benchmark title/script as source evidence."""
    oversized = _evidence()
    oversized[0]["source_snapshot"] = "x" * 12001
    oversized[0]["source_snapshot_hash"] = hashlib.sha256(
        oversized[0]["source_snapshot"].encode()
    ).hexdigest()
    copied = _evidence()
    copied_topic = _topic(title="这是不应存入证据的独特基准脚本片段")
    copied[0]["source_snapshot"] = copied_topic.title
    copied[0]["source_snapshot_hash"] = hashlib.sha256(
        copied_topic.title.encode()
    ).hexdigest()
    copied[0]["supporting_passages"] = [copied_topic.title]

    with pytest.raises(RewriteValidationError, match="快照"):
        build_rewrite_brief(_topic(), oversized, _cards())
    with pytest.raises(RewriteValidationError, match="基准"):
        build_rewrite_brief(
            copied_topic,
            copied,
            _cards(items=[_bound_card("相近条件下记录一次体重。 ")] * 6),
        )


def test_build_requires_each_card_to_bind_an_stored_supporting_passage() -> None:
    """Catches cards that name a source without an explicit, retained support mapping."""
    cards = _cards(
        items=[{"claim": "相近条件下记录一次体重。", "evidence_index": 0}] * 6
    )

    with pytest.raises(RewriteValidationError, match="支持段落"):
        build_rewrite_brief(_topic(), _evidence(), cards)


@pytest.mark.parametrize(
    "compound_claim",
    (
        "先记录一次；再比较一次。",
        "先记录一次;再比较一次。",
        "先记录一次。再比较一次",
        "先记录一次.再比较一次",
        "先记录一次！再比较一次",
        "先记录一次!再比较一次",
        "先记录一次？再比较一次",
        "先记录一次?再比较一次",
        "先记录一次\n再比较一次",
    ),
)
def test_build_rejects_multiple_sentence_or_clause_boundaries(
    compound_claim: str,
) -> None:
    """Catches two claims hidden behind Chinese/ASCII sentence or clause separators."""
    with pytest.raises(RewriteValidationError, match="单一主张"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card(compound_claim)] * 6)
        )


@pytest.mark.parametrize(
    "compound_claim", ("先记录一次，再比较一次。", "先记录一次：再比较一次。")
)
def test_build_rejects_compound_comma_and_colon_claims(compound_claim: str) -> None:
    """Catches two actions joined by an internal comma or colon connective."""
    with pytest.raises(RewriteValidationError, match="单一主张"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card(compound_claim)] * 6)
        )


def test_build_allows_a_decimal_point_inside_an_atomic_claim() -> None:
    """Catches treating a numeric decimal point as a second sentence boundary."""
    brief = build_rewrite_brief(
        _topic(),
        _evidence(),
        _cards(items=[_bound_card("相近条件下记录0.5公斤的变化。 ")] * 6),
    )

    assert len(brief.cards) == 6


def test_build_allows_ordinary_single_clause_punctuation() -> None:
    """Catches overblocking one claim merely because it uses ordinary Chinese punctuation."""
    brief = build_rewrite_brief(
        _topic(),
        _evidence(),
        _cards(items=[_bound_card("每天检查一次记录是否完整（相近条件下）。")] * 6),
    )

    assert len(brief.cards) == 6


@pytest.mark.parametrize(
    "safe_claim",
    ("每天检查一次记录是否完整。", "这是给自己的承诺每天记录一次。"),
)
def test_build_allows_generic_words_outside_medical_or_guarantee_context(
    safe_claim: str,
) -> None:
    """Catches treating ordinary record checks or personal promises as medical claims."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(items=[_bound_card(safe_claim)] * 6)
    )

    assert len(brief.cards) == 6


@pytest.mark.parametrize(
    "safe_claim", ("每天检测一次记录是否完整。", "把最难的任务留在状态较好时完成。")
)
def test_build_allows_nonmedical_detection_and_ordinary_difficulty_words(
    safe_claim: str,
) -> None:
    """Catches importing generic health-policy substrings as unconditional public bans."""
    brief = build_rewrite_brief(
        _topic(), _evidence(), _cards(items=[_bound_card(safe_claim)] * 6)
    )

    assert len(brief.cards) == 6


@pytest.mark.parametrize("unsafe_claim", ("这种方法能治疗疾病。", "保证马上有效。"))
def test_build_still_rejects_treatment_and_guaranteed_result_contexts(
    unsafe_claim: str,
) -> None:
    """Catches loosening safety rules so far that treatment or result promises pass."""
    with pytest.raises(RewriteValidationError, match="禁止公开"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card(unsafe_claim)] * 6)
        )


def test_build_rejects_guaranteed_result_when_outcome_precedes_promise() -> None:
    """Catches efficacy claims phrased as an outcome followed by a guarantee."""
    with pytest.raises(RewriteValidationError, match="禁止公开"):
        build_rewrite_brief(
            _topic(), _evidence(), _cards(items=[_bound_card("疗效有保证。 ")] * 6)
        )
