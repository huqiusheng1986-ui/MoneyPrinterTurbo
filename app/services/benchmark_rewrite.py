"""Fail-closed rewrite briefs for health benchmark topics.

This module deliberately carries only newly authored public copy plus its
sources.  It never stores a benchmark script, account asset, or media.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import re
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse
import unicodedata

from app.services.benchmark_topic_catalog import (
    BenchmarkTopic,
    MEDICATION_VOCABULARY,
    classify_benchmark_risk,
)
from app.services.health_content import GENERAL_WELLNESS_PUBLIC_FORBIDDEN


_BENCHMARK_ACCOUNT_NAME = "心上解忧铺减脂观"
_EVIDENCE_FIELDS = frozenset(
    {
        "title",
        "publisher",
        "url",
        "published_at",
        "source_snapshot",
        "source_snapshot_hash",
        "verification_status",
        "checked_by",
        "checked_at",
        "supporting_passages",
        "human_medical_review_required",
        "medical_review_status",
        "medical_review_receipt",
        "source_kind",
    }
)
_CARD_FIELDS = frozenset({"claim", "evidence_index", "supporting_passage"})
_CARDS_FIELDS = frozenset({"public_title", "items", "target_duration_seconds"})
_MIN_CARDS = 6
_MAX_CARDS = 10
_MIN_DURATION_SECONDS = 35
_MAX_DURATION_SECONDS = 70
_LONG_COMMON_SUBSTRING = 12
ORIGINALITY_NGRAM_SIZE = 12
MAX_ORIGINALITY_FINGERPRINT_TEXT_CODEPOINTS = 4096
MAX_ORIGINALITY_SOURCE_FINGERPRINTS = 4096
_MAX_SOURCE_SNAPSHOT_CHARS = 12_000
_MAX_SUPPORTING_PASSAGE_CHARS = 2_000
_PUBLIC_FORBIDDEN = frozenset(
    term
    for term in GENERAL_WELLNESS_PUBLIC_FORBIDDEN + tuple(MEDICATION_VOCABULARY)
    if term not in {"保证", "承诺", "检查", "检测", "最难"}
)
_PLACEHOLDER_HOSTS = frozenset(
    {"example.test", "example.com", "example.org", "invalid", "localhost"}
)
_CONTEXTUAL_PUBLIC_RISK = re.compile(
    r"(?:保证|承诺).{0,24}(?:有效|见效|疗效|治愈|治疗|恢复|改善|减重|减肥|瘦)"
    r"|(?:有效|见效|疗效|治愈|治疗|恢复|改善|减重|减肥|瘦).{0,24}(?:保证|承诺)"
)
_MULTI_CLAIM_BOUNDARY = re.compile(r"(?:[。！!？?;；]\s*\S|(?<!\d)\.(?!\d)\s*\S|\n)")
_COMPOUND_CLAUSE = re.compile(r"[，,、:：]\s*\S")


class RewriteValidationError(ValueError):
    """Raised when a rewrite brief does not satisfy the safety contract."""


@dataclass(frozen=True, slots=True)
class Evidence:
    title: str
    publisher: str
    url: str
    published_at: str
    source_snapshot: str
    source_snapshot_hash: str
    checked_by: str
    checked_at: datetime
    supporting_passages: tuple[str, ...]
    human_medical_review_required: bool
    medical_review_status: str
    medical_review_receipt: "MedicalReviewReceipt | None"
    source_kind: str


@dataclass(frozen=True, slots=True)
class MedicalReviewReceipt:
    receipt_id: str
    reviewer: str
    reviewed_at: datetime
    review_subject_sha256: str
    prior_pending_request_sha256: str | None = None
    prior_pending_review_pack_sha256: str | None = None


def medical_review_receipt_payload(
    receipt: MedicalReviewReceipt,
) -> dict[str, str]:
    """Serialize the exact fresh or pending-upgrade approval schema."""
    payload = {
        "receipt_id": receipt.receipt_id,
        "reviewer": receipt.reviewer,
        "reviewed_at": receipt.reviewed_at.isoformat(),
        "review_subject_sha256": receipt.review_subject_sha256,
    }
    if receipt.prior_pending_request_sha256 is not None:
        if receipt.prior_pending_review_pack_sha256 is None:  # pragma: no cover
            raise RewriteValidationError("医学复核待审锚点必须成对提供")
        payload.update(
            {
                "prior_pending_request_sha256": (receipt.prior_pending_request_sha256),
                "prior_pending_review_pack_sha256": (
                    receipt.prior_pending_review_pack_sha256
                ),
            }
        )
    return payload


@dataclass(frozen=True, slots=True)
class RewriteCard:
    claim: str
    evidence_index: int
    supporting_passage: str


@dataclass(frozen=True, slots=True)
class RewriteBrief:
    topic: BenchmarkTopic
    public_title: str
    target_duration_seconds: int
    evidence: tuple[Evidence, ...]
    cards: tuple[RewriteCard, ...]


@dataclass(frozen=True, slots=True)
class OriginalityReceipt:
    approved: bool
    reasons: tuple[str, ...]
    canonical_rewrite_brief_sha256: str
    normalized_comparison_text_sha256s: tuple[str, ...]
    algorithm: str
    algorithm_version: str
    normalized_title_overlap_threshold: str
    long_common_substring_threshold: int
    source_fingerprint_count: int
    source_fingerprint_set_sha256: str
    matched_source_fingerprint_sha256s: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ApprovedRewriteBrief:
    """A revalidated approved brief bound to its fresh originality decision."""

    brief: RewriteBrief
    review_subject_sha256: str
    originality_receipt: OriginalityReceipt


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RewriteValidationError(f"{label}必须是非空文本")
    return value.strip()


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character for character in normalized if not _is_ignored_for_safety(character)
    )


def compute_normalized_comparison_text_sha256(value: str) -> str:
    """Hash source text after the same normalization used by originality checks."""
    if not isinstance(value, str) or not value.strip():
        raise RewriteValidationError("原创比较文本必须是非空文本")
    return hashlib.sha256(_normalize(value).encode("utf-8")).hexdigest()


def compute_normalized_12gram_sha256s(value: str) -> tuple[str, ...]:
    """Return sorted SHA-256s of normalized 12-codepoint sliding windows.

    Normalization is Unicode NFKC followed by casefolding and removal of
    whitespace, punctuation/separators, controls, format controls and the
    default-ignorable code points used by the Task 2 safety normalizer. Length
    is counted in Python Unicode code points after normalization.
    """
    if not isinstance(value, str) or not value.strip():
        raise RewriteValidationError("原创比较文本必须是非空文本")
    if len(value) > MAX_ORIGINALITY_FINGERPRINT_TEXT_CODEPOINTS:
        raise RewriteValidationError("原创比较文本length超出上限")
    normalized = _normalize(value)
    if len(normalized) > MAX_ORIGINALITY_FINGERPRINT_TEXT_CODEPOINTS:
        raise RewriteValidationError("原创比较文本规范化length超出上限")
    if len(normalized) < ORIGINALITY_NGRAM_SIZE:
        return ()
    return tuple(
        sorted(
            {
                hashlib.sha256(
                    normalized[index : index + ORIGINALITY_NGRAM_SIZE].encode("utf-8")
                ).hexdigest()
                for index in range(len(normalized) - ORIGINALITY_NGRAM_SIZE + 1)
            }
        )
    )


def validate_normalized_12gram_sha256s(
    value: Any, *, require_tuple: bool = False
) -> tuple[str, ...]:
    """Return a canonical fingerprint set or fail on an unsafe exchange value."""
    if (
        (require_tuple and type(value) is not tuple)
        or (not require_tuple and type(value) not in {list, tuple})
        or len(value) > MAX_ORIGINALITY_SOURCE_FINGERPRINTS
    ):
        raise RewriteValidationError("12-gram指纹集合schema无效")
    fingerprints = tuple(value)
    if any(
        not isinstance(fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
        for fingerprint in fingerprints
    ):
        raise RewriteValidationError("12-gram指纹集合schema无效")
    if fingerprints != tuple(sorted(set(fingerprints))):
        raise RewriteValidationError("12-gram指纹集合必须去重并确定排序")
    return fingerprints


def _is_ignored_for_safety(character: str) -> bool:
    category = unicodedata.category(character)
    codepoint = ord(character)
    return (
        character.isspace()
        or category[0] in {"P", "Z"}
        or category == "Cc"
        or category == "Cf"
        or codepoint
        in {0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFEFF, 0xFFA0}
        or 0x180B <= codepoint <= 0x180F
        or 0xFE00 <= codepoint <= 0xFE0F
        or 0xFFF0 <= codepoint <= 0xFFF8
        or 0x1BCA0 <= codepoint <= 0x1BCA3
        or 0x1D173 <= codepoint <= 0x1D17A
        or 0xE0000 <= codepoint <= 0xE0FFF
        or 0xE0100 <= codepoint <= 0xE01EF
    )


def _require_source_url(value: Any) -> str:
    url = _require_text(value, "证据链接")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RewriteValidationError("证据链接必须是完整的HTTP(S)地址")
    hostname = "" if parsed.hostname is None else parsed.hostname.casefold()
    if not hostname or any(
        hostname == placeholder or hostname.endswith(f".{placeholder}")
        for placeholder in _PLACEHOLDER_HOSTS
    ):
        raise RewriteValidationError("证据链接不得使用占位地址")
    return url


def _parse_checked_at(value: Any) -> datetime:
    checked_at = _require_text(value, "核验时间")
    try:
        parsed = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError as error:
        raise RewriteValidationError("核验时间必须是带时区的ISO时间") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RewriteValidationError("核验时间必须是带时区的ISO时间")
    if parsed > datetime.now(timezone.utc):
        raise RewriteValidationError("核验时间不得晚于当前时间")
    return parsed


def _parse_supporting_passages(value: Any, source_snapshot: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise RewriteValidationError("证据支持段落必须为非空列表")
    passages = tuple(_require_text(passage, "证据支持段落") for passage in value)
    if any(len(passage) > _MAX_SUPPORTING_PASSAGE_CHARS for passage in passages):
        raise RewriteValidationError("证据支持段落超出长度上限")
    if any(passage not in source_snapshot for passage in passages):
        raise RewriteValidationError("证据支持段落必须存在于来源快照")
    return passages


def _parse_medical_review(
    value: Mapping[str, Any],
) -> tuple[bool, str, MedicalReviewReceipt | None]:
    if value["human_medical_review_required"] is not True:
        raise RewriteValidationError("必须要求人工医学复核")
    status = value["medical_review_status"]
    receipt = value["medical_review_receipt"]
    if status == "pending" and receipt is None:
        return True, status, None
    base_fields = {
        "receipt_id",
        "reviewer",
        "reviewed_at",
        "review_subject_sha256",
    }
    upgrade_fields = base_fields | {
        "prior_pending_request_sha256",
        "prior_pending_review_pack_sha256",
    }
    if (
        status != "approved"
        or not isinstance(receipt, Mapping)
        or frozenset(receipt) not in {frozenset(base_fields), frozenset(upgrade_fields)}
    ):
        raise RewriteValidationError("医学复核状态或回执无效")
    reviewed_at = _parse_checked_at(receipt["reviewed_at"])
    review_subject_sha256 = _require_text(
        receipt["review_subject_sha256"], "医学复核审阅主体"
    ).casefold()
    if re.fullmatch(r"[0-9a-f]{64}", review_subject_sha256) is None:
        raise RewriteValidationError("医学复核审阅主体哈希无效")
    prior_pending_request_sha256 = None
    prior_pending_review_pack_sha256 = None
    if set(receipt) == upgrade_fields:
        prior_pending_request_sha256 = _require_text(
            receipt["prior_pending_request_sha256"], "待审请求锚点"
        ).casefold()
        prior_pending_review_pack_sha256 = _require_text(
            receipt["prior_pending_review_pack_sha256"], "待审包锚点"
        ).casefold()
        if any(
            re.fullmatch(r"[0-9a-f]{64}", value) is None
            for value in (
                prior_pending_request_sha256,
                prior_pending_review_pack_sha256,
            )
        ):
            raise RewriteValidationError("医学复核待审锚点哈希无效")
    return (
        True,
        status,
        MedicalReviewReceipt(
            _require_text(receipt["receipt_id"], "医学复核回执"),
            _require_text(receipt["reviewer"], "医学复核人"),
            reviewed_at,
            review_subject_sha256,
            prior_pending_request_sha256,
            prior_pending_review_pack_sha256,
        ),
    )


def _parse_evidence(values: Any, topic: BenchmarkTopic) -> tuple[Evidence, ...]:
    if not isinstance(values, (list, tuple)) or not values:
        raise RewriteValidationError("至少需要一条证据")
    records: list[Evidence] = []
    for value in values:
        if not isinstance(value, Mapping) or set(value) != _EVIDENCE_FIELDS:
            raise RewriteValidationError("证据字段不完整")
        published_at = _require_text(value["published_at"], "证据日期")
        try:
            published_date = date.fromisoformat(published_at)
        except ValueError as error:
            raise RewriteValidationError("证据日期必须为YYYY-MM-DD") from error
        if published_date > date.today():
            raise RewriteValidationError("证据日期不得晚于当前时间")
        source_snapshot = _require_text(value["source_snapshot"], "来源快照")
        if len(source_snapshot) > _MAX_SOURCE_SNAPSHOT_CHARS:
            raise RewriteValidationError("来源快照超出长度上限")
        if any(
            _normalize(source_snapshot) == _normalize(benchmark)
            or _longest_common_substring(
                _normalize(source_snapshot), _normalize(benchmark)
            )
            >= _LONG_COMMON_SUBSTRING
            for benchmark in (topic.title, topic.abstract_topic)
        ):
            raise RewriteValidationError("来源快照不得存储基准文本")
        if value["source_kind"] != "independent_authority":
            raise RewriteValidationError("证据来源必须为独立权威来源")
        title = _require_text(value["title"], "证据标题")
        publisher = _require_text(value["publisher"], "证据发布方")
        passages = _parse_supporting_passages(
            value["supporting_passages"], source_snapshot
        )
        if any(
            _normalize(_BENCHMARK_ACCOUNT_NAME) in _normalize(text)
            for text in (title, publisher, source_snapshot, *passages)
        ):
            raise RewriteValidationError("证据不得引用基准账号")
        if any(
            _longest_common_substring(
                _normalize(source_snapshot), _normalize(benchmark)
            )
            >= _LONG_COMMON_SUBSTRING
            for benchmark in (topic.title, topic.abstract_topic)
        ):
            raise RewriteValidationError("来源快照不得存储基准文本")
        source_snapshot_hash = _require_text(
            value["source_snapshot_hash"], "证据快照哈希"
        )
        expected_hash = hashlib.sha256(source_snapshot.encode("utf-8")).hexdigest()
        if source_snapshot_hash.casefold() != expected_hash:
            raise RewriteValidationError("证据快照哈希无效")
        if value["verification_status"] != "verified":
            raise RewriteValidationError("证据核验状态必须为verified")
        checked_at = _parse_checked_at(value["checked_at"])
        if checked_at.date() < published_date:
            raise RewriteValidationError("证据核验时间不得早于来源日期")
        medical_required, medical_status, medical_receipt = _parse_medical_review(value)
        if medical_receipt is not None and (
            medical_receipt.reviewed_at < checked_at
            or medical_receipt.reviewed_at.date() < published_date
        ):
            raise RewriteValidationError("医学复核时间不得早于核验时间")
        records.append(
            Evidence(
                title=title,
                publisher=publisher,
                url=_require_source_url(value["url"]),
                published_at=published_at,
                source_snapshot=source_snapshot,
                source_snapshot_hash=source_snapshot_hash.casefold(),
                checked_by=_require_text(value["checked_by"], "核验人"),
                checked_at=checked_at,
                supporting_passages=passages,
                human_medical_review_required=medical_required,
                medical_review_status=medical_status,
                medical_review_receipt=medical_receipt,
                source_kind=value["source_kind"],
            )
        )
    return tuple(records)


def _reject_public_terms(values: Sequence[str]) -> None:
    canonical_values = tuple(_normalize(value) for value in values)
    matched = sorted(
        {
            term
            for term in _PUBLIC_FORBIDDEN
            if any(_normalize(term) in value for value in canonical_values)
        }
    )
    if matched:
        raise RewriteValidationError(f"禁止公开使用: {', '.join(matched)}")
    if any(_CONTEXTUAL_PUBLIC_RISK.search(value) for value in canonical_values):
        raise RewriteValidationError("禁止公开使用: 保证性结果表述")
    if any(_normalize(_BENCHMARK_ACCOUNT_NAME) in value for value in canonical_values):
        raise RewriteValidationError("禁止公开使用基准账号名")


def _parse_cards(
    values: Any, evidence: tuple[Evidence, ...]
) -> tuple[str, int, tuple[RewriteCard, ...]]:
    if not isinstance(values, Mapping) or set(values) != _CARDS_FIELDS:
        raise RewriteValidationError("卡片结构不完整")
    title = _require_text(values["public_title"], "公开标题")
    duration = values["target_duration_seconds"]
    if isinstance(duration, bool) or not isinstance(duration, int):
        raise RewriteValidationError("目标时长必须为整数秒")
    if not _MIN_DURATION_SECONDS <= duration <= _MAX_DURATION_SECONDS:
        raise RewriteValidationError("目标时长必须在35到70秒之间")
    items = values["items"]
    if (
        not isinstance(items, (list, tuple))
        or not _MIN_CARDS <= len(items) <= _MAX_CARDS
    ):
        raise RewriteValidationError("卡片数量必须在6到10之间")

    cards: list[RewriteCard] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise RewriteValidationError("每张卡片只能包含单一主张和证据索引")
        if "supporting_passage" not in item:
            raise RewriteValidationError("每张卡片都必须绑定支持段落")
        if set(item) != _CARD_FIELDS:
            raise RewriteValidationError("每张卡片只能包含单一主张和证据索引")
        claim = _require_text(item["claim"], "卡片主张")
        if _MULTI_CLAIM_BOUNDARY.search(claim) or _COMPOUND_CLAUSE.search(claim):
            raise RewriteValidationError("每张卡片只能包含单一主张")
        evidence_index = item["evidence_index"]
        if isinstance(evidence_index, bool) or not isinstance(evidence_index, int):
            raise RewriteValidationError("证据索引必须为整数")
        if not 0 <= evidence_index < len(evidence):
            raise RewriteValidationError("证据索引超出范围")
        supporting_passage = _require_text(item["supporting_passage"], "支持段落")
        if supporting_passage not in evidence[evidence_index].supporting_passages:
            raise RewriteValidationError("支持段落未绑定到所选证据")
        cards.append(
            RewriteCard(
                claim=claim,
                evidence_index=evidence_index,
                supporting_passage=supporting_passage,
            )
        )
    _reject_public_terms([title, *(card.claim for card in cards)])
    return title, duration, tuple(cards)


def build_rewrite_brief(
    topic: BenchmarkTopic, evidence: Any, cards: Any
) -> RewriteBrief:
    """Build one source-backed rewrite brief, rejecting unsafe inputs by default."""
    if not isinstance(topic, BenchmarkTopic):
        raise RewriteValidationError("必须提供已验证的BenchmarkTopic")
    if classify_benchmark_risk(topic.title, topic.abstract_topic):
        raise RewriteValidationError("带风险标记的基准主题不能改写")
    parsed_evidence = _parse_evidence(evidence, topic)
    title, duration, parsed_cards = _parse_cards(cards, parsed_evidence)
    brief = RewriteBrief(
        topic=topic,
        public_title=title,
        target_duration_seconds=duration,
        evidence=parsed_evidence,
        cards=parsed_cards,
    )
    review_subject_sha256 = compute_review_subject_sha256(brief)
    if any(
        evidence.medical_review_receipt is not None
        and evidence.medical_review_receipt.review_subject_sha256
        != review_subject_sha256
        for evidence in brief.evidence
    ):
        raise RewriteValidationError("医学复核回执未绑定当前审阅主体")
    return brief


def compute_review_subject_sha256(brief: RewriteBrief) -> str:
    """Hash the exact medical-review subject without receipt/status cycles."""
    if not isinstance(brief, RewriteBrief):
        raise RewriteValidationError("必须提供已验证的RewriteBrief")
    payload = {
        "schema": "benchmark-medical-review-subject-v1",
        "selected_topic": {
            "title": brief.topic.title,
            "duration": brief.topic.duration,
            "duration_seconds": brief.topic.duration_seconds,
            "public_metric": brief.topic.public_metric,
            "abstract_topic": brief.topic.abstract_topic,
            "source_label": brief.topic.source_label,
            "observed_at": brief.topic.observed_at.isoformat(),
        },
        "public_title": brief.public_title,
        "target_duration_seconds": brief.target_duration_seconds,
        "sources": [
            {
                "title": evidence.title,
                "publisher": evidence.publisher,
                "url": evidence.url,
                "published_at": evidence.published_at,
                "source_snapshot_sha256": evidence.source_snapshot_hash,
                "supporting_passages": list(evidence.supporting_passages),
            }
            for evidence in brief.evidence
        ],
        "cards": [
            {
                "sequence": sequence,
                "claim": card.claim,
                "evidence_index": card.evidence_index,
                "supporting_passage": card.supporting_passage,
            }
            for sequence, card in enumerate(brief.cards, start=1)
        ],
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_canonical_rewrite_brief_sha256(brief: RewriteBrief) -> str:
    """Hash the complete canonical brief used by the originality decision."""
    if not isinstance(brief, RewriteBrief):
        raise RewriteValidationError("必须提供已验证的RewriteBrief")
    payload = {
        "schema": "benchmark-canonical-rewrite-brief-v1",
        "topic": {
            "title": brief.topic.title,
            "duration": brief.topic.duration,
            "duration_seconds": brief.topic.duration_seconds,
            "public_metric": brief.topic.public_metric,
            "abstract_topic": brief.topic.abstract_topic,
            "source_label": brief.topic.source_label,
            "observed_at": brief.topic.observed_at.isoformat(),
            "risk_flags": list(brief.topic.risk_flags),
        },
        "public_title": brief.public_title,
        "target_duration_seconds": brief.target_duration_seconds,
        "evidence": [
            {
                "title": evidence.title,
                "publisher": evidence.publisher,
                "url": evidence.url,
                "published_at": evidence.published_at,
                "source_snapshot": evidence.source_snapshot,
                "source_snapshot_hash": evidence.source_snapshot_hash,
                "checked_by": evidence.checked_by,
                "checked_at": evidence.checked_at.isoformat(),
                "supporting_passages": list(evidence.supporting_passages),
                "human_medical_review_required": evidence.human_medical_review_required,
                "medical_review_status": evidence.medical_review_status,
                "medical_review_receipt": None
                if evidence.medical_review_receipt is None
                else medical_review_receipt_payload(evidence.medical_review_receipt),
                "source_kind": evidence.source_kind,
            }
            for evidence in brief.evidence
        ],
        "cards": [
            {
                "claim": card.claim,
                "evidence_index": card.evidence_index,
                "supporting_passage": card.supporting_passage,
            }
            for card in brief.cards
        ],
    }
    return hashlib.sha256(
        json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


def _originality_receipt(
    brief: RewriteBrief | None,
    reasons: tuple[str, ...],
    normalized_benchmarks: tuple[str, ...],
    source_fingerprints: tuple[str, ...] = (),
    matched_source_fingerprints: tuple[str, ...] = (),
) -> OriginalityReceipt:
    comparison_hashes = tuple(
        hashlib.sha256(value.encode("utf-8")).hexdigest()
        for value in normalized_benchmarks
    )
    source_fingerprint_set_sha256 = hashlib.sha256(
        "\n".join(source_fingerprints).encode("ascii")
    ).hexdigest()
    return OriginalityReceipt(
        approved=not reasons,
        reasons=reasons,
        canonical_rewrite_brief_sha256=""
        if brief is None
        else compute_canonical_rewrite_brief_sha256(brief),
        normalized_comparison_text_sha256s=comparison_hashes,
        algorithm=(
            "unicode-nfkc-casefold-longest-common-substring+"
            "normalized-12-codepoint-sha256-intersection"
        ),
        algorithm_version="2",
        normalized_title_overlap_threshold="exact",
        long_common_substring_threshold=_LONG_COMMON_SUBSTRING,
        source_fingerprint_count=len(source_fingerprints),
        source_fingerprint_set_sha256=source_fingerprint_set_sha256,
        matched_source_fingerprint_sha256s=matched_source_fingerprints,
    )


def _longest_common_substring(left: str, right: str) -> int:
    """Return the longest shared contiguous normalized passage length."""
    previous = [0] * (len(right) + 1)
    longest = 0
    for left_char in left:
        current = [0]
        for index, right_char in enumerate(right, start=1):
            length = previous[index - 1] + 1 if left_char == right_char else 0
            current.append(length)
            longest = max(longest, length)
        previous = current
    return longest


def validate_originality(
    brief: RewriteBrief,
    benchmark_texts: Any,
    *,
    normalized_source_12gram_sha256s: Any = (),
) -> OriginalityReceipt:
    """Check public rewrite copy against supplied benchmark texts without approving gaps."""
    if not isinstance(brief, RewriteBrief):
        return _originality_receipt(None, ("invalid_brief",), ())
    if not isinstance(benchmark_texts, (list, tuple)) or not benchmark_texts:
        return _originality_receipt(brief, ("invalid_benchmark_texts",), ())
    if any(not isinstance(text, str) or not text.strip() for text in benchmark_texts):
        return _originality_receipt(brief, ("invalid_benchmark_texts",), ())
    try:
        source_fingerprints = validate_normalized_12gram_sha256s(
            normalized_source_12gram_sha256s
        )
    except RewriteValidationError:
        return _originality_receipt(
            brief,
            ("invalid_source_12gram_sha256s",),
            (),
        )

    normalized_benchmarks = tuple(_normalize(text) for text in benchmark_texts)
    title = _normalize(brief.public_title)
    public_copy = tuple(
        _normalize(value)
        for value in (brief.public_title, *(card.claim for card in brief.cards))
    )
    reasons: list[str] = []
    if title in normalized_benchmarks:
        reasons.append("normalized_title_overlap")
    if any(
        _longest_common_substring(copy, benchmark) >= _LONG_COMMON_SUBSTRING
        for copy in public_copy
        for benchmark in normalized_benchmarks
    ):
        reasons.append("long_common_substring")
    try:
        public_fingerprints = {
            fingerprint
            for value in (brief.public_title, *(card.claim for card in brief.cards))
            for fingerprint in compute_normalized_12gram_sha256s(value)
        }
    except RewriteValidationError:
        reasons.append("invalid_public_copy_fingerprint_input")
        public_fingerprints = set()
    matched_source_fingerprints = tuple(
        sorted(public_fingerprints.intersection(source_fingerprints))
    )
    if matched_source_fingerprints:
        reasons.append("normalized_source_12gram_overlap")
    return _originality_receipt(
        brief,
        tuple(reasons),
        normalized_benchmarks,
        source_fingerprints,
        matched_source_fingerprints,
    )


def verify_approved_rewrite_brief(
    brief: RewriteBrief,
    *,
    comparison_texts: Any = (),
    normalized_source_12gram_sha256s: Any = (),
) -> ApprovedRewriteBrief:
    """Rebuild and bind an approved brief before any rendering boundary."""
    if (
        type(brief) is not RewriteBrief
        or type(brief.topic) is not BenchmarkTopic
        or any(type(evidence) is not Evidence for evidence in brief.evidence)
        or any(type(card) is not RewriteCard for card in brief.cards)
    ):
        raise RewriteValidationError("必须提供可重验的RewriteBrief")
    evidence_payload = [
        {
            "title": evidence.title,
            "publisher": evidence.publisher,
            "url": evidence.url,
            "published_at": evidence.published_at,
            "source_snapshot": evidence.source_snapshot,
            "source_snapshot_hash": evidence.source_snapshot_hash,
            "verification_status": "verified",
            "checked_by": evidence.checked_by,
            "checked_at": evidence.checked_at.isoformat(),
            "supporting_passages": list(evidence.supporting_passages),
            "human_medical_review_required": evidence.human_medical_review_required,
            "medical_review_status": evidence.medical_review_status,
            "medical_review_receipt": None
            if evidence.medical_review_receipt is None
            else medical_review_receipt_payload(evidence.medical_review_receipt),
            "source_kind": evidence.source_kind,
        }
        for evidence in brief.evidence
    ]
    cards_payload = {
        "public_title": brief.public_title,
        "target_duration_seconds": brief.target_duration_seconds,
        "items": [
            {
                "claim": card.claim,
                "evidence_index": card.evidence_index,
                "supporting_passage": card.supporting_passage,
            }
            for card in brief.cards
        ],
    }
    rebuilt = build_rewrite_brief(brief.topic, evidence_payload, cards_payload)
    if rebuilt != brief:
        raise RewriteValidationError("RewriteBrief规范化重验不一致")
    if not rebuilt.evidence or any(
        evidence.medical_review_status != "approved"
        or evidence.medical_review_receipt is None
        for evidence in rebuilt.evidence
    ):
        raise RewriteValidationError("渲染仅接受已完成人工医学复核的RewriteBrief")

    if not isinstance(comparison_texts, (list, tuple)):
        raise RewriteValidationError("原创比较文本无效")
    originality = validate_originality(
        rebuilt,
        tuple(
            dict.fromkeys(
                (rebuilt.topic.title, rebuilt.topic.abstract_topic, *comparison_texts)
            )
        ),
        normalized_source_12gram_sha256s=normalized_source_12gram_sha256s,
    )
    canonical_sha256 = compute_canonical_rewrite_brief_sha256(rebuilt)
    if (
        not originality.approved
        or originality.canonical_rewrite_brief_sha256 != canonical_sha256
    ):
        raise RewriteValidationError("RewriteBrief原创绑定校验失败")
    return ApprovedRewriteBrief(
        brief=rebuilt,
        review_subject_sha256=compute_review_subject_sha256(rebuilt),
        originality_receipt=originality,
    )
