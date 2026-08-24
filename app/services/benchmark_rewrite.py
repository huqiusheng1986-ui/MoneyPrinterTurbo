"""Fail-closed rewrite briefs for health benchmark topics.

This module deliberately carries only newly authored public copy plus its
sources.  It never stores a benchmark script, account asset, or media.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse
import unicodedata

from app.services.benchmark_topic_catalog import BenchmarkTopic
from app.services.health_content import GENERAL_WELLNESS_PUBLIC_FORBIDDEN


_BENCHMARK_ACCOUNT_NAME = "心上解忧铺减脂观"
_EVIDENCE_FIELDS = frozenset({"title", "publisher", "url", "published_at"})
_CARD_FIELDS = frozenset({"claim", "evidence_index"})
_CARDS_FIELDS = frozenset({"public_title", "items", "target_duration_seconds"})
_MIN_CARDS = 6
_MAX_CARDS = 10
_MIN_DURATION_SECONDS = 35
_MAX_DURATION_SECONDS = 70
_LONG_COMMON_SUBSTRING = 12
_PUBLIC_FORBIDDEN = frozenset(
    GENERAL_WELLNESS_PUBLIC_FORBIDDEN
    + ("药物", "用药", "吃药", "服药", "停药", "保证", "承诺")
)


class RewriteValidationError(ValueError):
    """Raised when a rewrite brief does not satisfy the safety contract."""


@dataclass(frozen=True, slots=True)
class Evidence:
    title: str
    publisher: str
    url: str
    published_at: str


@dataclass(frozen=True, slots=True)
class RewriteCard:
    claim: str
    evidence_index: int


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


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RewriteValidationError(f"{label}必须是非空文本")
    return value.strip()


def _normalize(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def _require_source_url(value: Any) -> str:
    url = _require_text(value, "证据链接")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RewriteValidationError("证据链接必须是完整的HTTP(S)地址")
    return url


def _parse_evidence(values: Any) -> tuple[Evidence, ...]:
    if not isinstance(values, (list, tuple)) or not values:
        raise RewriteValidationError("至少需要一条证据")
    records: list[Evidence] = []
    for value in values:
        if not isinstance(value, Mapping) or set(value) != _EVIDENCE_FIELDS:
            raise RewriteValidationError("证据字段不完整")
        published_at = _require_text(value["published_at"], "证据日期")
        try:
            date.fromisoformat(published_at)
        except ValueError as error:
            raise RewriteValidationError("证据日期必须为YYYY-MM-DD") from error
        records.append(
            Evidence(
                title=_require_text(value["title"], "证据标题"),
                publisher=_require_text(value["publisher"], "证据发布方"),
                url=_require_source_url(value["url"]),
                published_at=published_at,
            )
        )
    return tuple(records)


def _reject_public_terms(values: Sequence[str]) -> None:
    matched = sorted(
        {term for term in _PUBLIC_FORBIDDEN if any(term in value for value in values)}
    )
    if matched:
        raise RewriteValidationError(f"禁止公开使用: {', '.join(matched)}")
    if any(_BENCHMARK_ACCOUNT_NAME in value for value in values):
        raise RewriteValidationError("禁止公开使用基准账号名")


def _parse_cards(values: Any, evidence_count: int) -> tuple[str, int, tuple[RewriteCard, ...]]:
    if not isinstance(values, Mapping) or set(values) != _CARDS_FIELDS:
        raise RewriteValidationError("卡片结构不完整")
    title = _require_text(values["public_title"], "公开标题")
    duration = values["target_duration_seconds"]
    if isinstance(duration, bool) or not isinstance(duration, int):
        raise RewriteValidationError("目标时长必须为整数秒")
    if not _MIN_DURATION_SECONDS <= duration <= _MAX_DURATION_SECONDS:
        raise RewriteValidationError("目标时长必须在35到70秒之间")
    items = values["items"]
    if not isinstance(items, (list, tuple)) or not _MIN_CARDS <= len(items) <= _MAX_CARDS:
        raise RewriteValidationError("卡片数量必须在6到10之间")

    cards: list[RewriteCard] = []
    for item in items:
        if not isinstance(item, Mapping) or set(item) != _CARD_FIELDS:
            raise RewriteValidationError("每张卡片只能包含单一主张和证据索引")
        claim = _require_text(item["claim"], "卡片主张")
        if "\n" in claim or claim.count("。") > 1:
            raise RewriteValidationError("每张卡片只能包含单一主张")
        evidence_index = item["evidence_index"]
        if isinstance(evidence_index, bool) or not isinstance(evidence_index, int):
            raise RewriteValidationError("证据索引必须为整数")
        if not 0 <= evidence_index < evidence_count:
            raise RewriteValidationError("证据索引超出范围")
        cards.append(RewriteCard(claim=claim, evidence_index=evidence_index))
    _reject_public_terms([title, *(card.claim for card in cards)])
    return title, duration, tuple(cards)


def build_rewrite_brief(
    topic: BenchmarkTopic, evidence: Any, cards: Any
) -> RewriteBrief:
    """Build one source-backed rewrite brief, rejecting unsafe inputs by default."""
    if not isinstance(topic, BenchmarkTopic):
        raise RewriteValidationError("必须提供已验证的BenchmarkTopic")
    if topic.risk_flags:
        raise RewriteValidationError("带风险标记的基准主题不能改写")
    parsed_evidence = _parse_evidence(evidence)
    title, duration, parsed_cards = _parse_cards(cards, len(parsed_evidence))
    return RewriteBrief(
        topic=topic,
        public_title=title,
        target_duration_seconds=duration,
        evidence=parsed_evidence,
        cards=parsed_cards,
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
    brief: RewriteBrief, benchmark_texts: Any
) -> OriginalityReceipt:
    """Check public rewrite copy against supplied benchmark texts without approving gaps."""
    if not isinstance(brief, RewriteBrief):
        return OriginalityReceipt(False, ("invalid_brief",))
    if not isinstance(benchmark_texts, (list, tuple)) or not benchmark_texts:
        return OriginalityReceipt(False, ("invalid_benchmark_texts",))
    if any(not isinstance(text, str) or not text.strip() for text in benchmark_texts):
        return OriginalityReceipt(False, ("invalid_benchmark_texts",))

    normalized_benchmarks = tuple(_normalize(text) for text in benchmark_texts)
    title = _normalize(brief.public_title)
    public_copy = tuple(_normalize(value) for value in (brief.public_title, *(card.claim for card in brief.cards)))
    reasons: list[str] = []
    if title in normalized_benchmarks:
        reasons.append("normalized_title_overlap")
    if any(
        _longest_common_substring(copy, benchmark) >= _LONG_COMMON_SUBSTRING
        for copy in public_copy
        for benchmark in normalized_benchmarks
    ):
        reasons.append("long_common_substring")
    return OriginalityReceipt(not reasons, tuple(reasons))
