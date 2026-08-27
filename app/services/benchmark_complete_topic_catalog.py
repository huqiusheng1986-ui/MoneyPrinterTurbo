"""Offline catalog exchange and production gate for public topic observations.

The exchange deliberately retains only public titles and an allow-listed audit
trail from :mod:`wx_channel_topic_import`.  It never stores media, scripts,
transcripts, thumbnails, credentials, or target-brand assets.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any, Literal, Mapping

from app.services.benchmark_topic_catalog import contains_media_location
from app.services.wx_channel_topic_import import (
    WxChannelTopicImport,
    WxChannelTopicImportError,
    import_wx_channel_topic_export,
)


SCHEMA = "benchmark-complete-topic-catalog-v2"
BENCHMARK_DIRECTORY = (
    Path(__file__).parents[2] / "09_泛健康日更" / "benchmark" / "心上解忧铺减脂观"
)
SEED_PATH = BENCHMARK_DIRECTORY / "public-topic-catalog-v2.json"
_CATALOG_FIELDS = frozenset(
    {
        "schema",
        "target_account",
        "search_index_video_count",
        "search_index_video_count_evidence",
        "account_original_content_count",
        "account_original_content_count_evidence",
        "collected_count",
        "is_complete",
        "topics",
        "duplicate_audit",
    }
)
_TOPIC_FIELDS = frozenset(
    {
        "source_topic_id",
        "raw_title",
        "normalized_title",
        "observation_kind",
        "source_evidence",
    }
)
_AUDIT_FIELDS = frozenset(
    {"raw_title", "normalized_title", "merged_into_topic_id", "source_evidence"}
)
_EVIDENCE_FIELDS = frozenset(
    {
        "kind",
        "source_file",
        "source_sha256",
        "export_format",
        "row_numbers",
        "observed_at",
    }
)
_UI_OBSERVATION_FIELDS = frozenset(
    {
        "schema",
        "target_account",
        "observed_at",
        "collection_method",
        "account_claims",
        "bottom_reached",
        "page_evidence",
        "topics",
    }
)
_UI_ACCOUNT_CLAIMS_FIELDS = frozenset(
    {"search_index_video_count", "account_original_content_count"}
)
_UI_PAGE_EVIDENCE_FIELDS = frozenset(
    {"label", "unique_total", "screenshot_sha256", "text_sha256"}
)
_UI_TOPIC_FIELDS = frozenset({"row_number", "raw_title"})
_REWRITE_FIELDS = frozenset(
    {
        "source_topic_id",
        "rewritten_angle",
        "rewritten_title",
        "sufficiently_different_reason",
        "difference_details",
        "prohibited_similarities",
    }
)
_DIFFERENCE_FIELDS = frozenset(
    {"new_audience_or_problem", "new_outline", "new_treatment"}
)
_PROHIBITED_SIMILARITIES = frozenset(
    {
        "source scripts",
        "source structure",
        "source wording",
        "source thumbnails",
        "source characters",
        "source brand identity",
        "source media",
    }
)
_RED_RISK = re.compile(
    r"(?:司美格鲁肽|替尔扎肽|药|用药|吃药|服药|剂量|用量|\d+(?:\.\d+)?\s*(?:mg|毫克|克)|保证|承诺|必(?:定|然)?瘦|包瘦)",
    re.IGNORECASE,
)
_YELLOW_RISK = re.compile(
    r"(?:快速(?:减肥|减重|瘦|掉秤)|(?:\d+\s*(?:天|周|月)).{0,6}(?:减肥|减重|瘦|掉秤)|断食|不吃(?:东西|饭)?|空腹|挨饿|饿(?:肚子)?|消耗脂肪|燃脂|(?:基础)?代谢|黄金(?:期|\d+天))",
    re.IGNORECASE,
)


class CatalogExchangeError(ValueError):
    """Raised when a public-topic exchange violates its safe schema."""


RiskLevel = Literal["red", "yellow", "green"]


@dataclass(frozen=True, slots=True)
class CatalogTopic:
    source_topic_id: str
    raw_title: str
    normalized_title: str
    observation_kind: Literal["seed_observation", "imported_record"]
    source_evidence: tuple[dict[str, object], ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "source_topic_id": self.source_topic_id,
            "raw_title": self.raw_title,
            "normalized_title": self.normalized_title,
            "observation_kind": self.observation_kind,
            "source_evidence": [dict(item) for item in self.source_evidence],
        }


@dataclass(frozen=True, slots=True)
class DuplicateAudit:
    raw_title: str
    normalized_title: str
    merged_into_topic_id: str
    source_evidence: tuple[dict[str, object], ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "raw_title": self.raw_title,
            "normalized_title": self.normalized_title,
            "merged_into_topic_id": self.merged_into_topic_id,
            "source_evidence": [dict(item) for item in self.source_evidence],
        }


@dataclass(frozen=True, slots=True)
class CompleteTopicCatalog:
    target_account: str
    search_index_video_count: int | None
    search_index_video_count_evidence: dict[str, object] | None
    account_original_content_count: int | None
    account_original_content_count_evidence: dict[str, object] | None
    collected_count: int
    is_complete: bool
    topics: tuple[CatalogTopic, ...]
    duplicate_audit: tuple[DuplicateAudit, ...]
    schema: str = SCHEMA

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "target_account": self.target_account,
            "search_index_video_count": self.search_index_video_count,
            "search_index_video_count_evidence": (
                None
                if self.search_index_video_count_evidence is None
                else dict(self.search_index_video_count_evidence)
            ),
            "account_original_content_count": self.account_original_content_count,
            "account_original_content_count_evidence": (
                None
                if self.account_original_content_count_evidence is None
                else dict(self.account_original_content_count_evidence)
            ),
            "collected_count": self.collected_count,
            "is_complete": self.is_complete,
            "topics": [topic.to_dict() for topic in self.topics],
            "duplicate_audit": [item.to_dict() for item in self.duplicate_audit],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2)


@dataclass(frozen=True, slots=True)
class ProductionGate:
    allowed: bool
    risk: RiskLevel
    reason: str


@dataclass(frozen=True, slots=True)
class OriginalAdjacentRewrite:
    source_topic_id: str
    rewritten_angle: str
    rewritten_title: str
    sufficiently_different_reason: str
    difference_details: tuple[tuple[str, str], ...]
    prohibited_similarities: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "source_topic_id": self.source_topic_id,
            "rewritten_angle": self.rewritten_angle,
            "rewritten_title": self.rewritten_title,
            "sufficiently_different_reason": self.sufficiently_different_reason,
            "difference_details": dict(self.difference_details),
            "prohibited_similarities": list(self.prohibited_similarities),
        }


def normalize_topic_title(value: str) -> str:
    """Make title equivalence deterministic while retaining the raw title separately."""
    if not isinstance(value, str):
        raise CatalogExchangeError("title")
    normalized = "".join(unicodedata.normalize("NFKC", value).casefold().split())
    if not normalized:
        raise CatalogExchangeError("title")
    return normalized


_LEGACY_TOPIC_IDS_BY_NORMALIZED_TITLE = {
    normalize_topic_title(title): topic_id
    for title, topic_id in (
        ("减肥的黄金40天要来了！为什么三伏天是减脂的黄金期？", "topic-seed-01"),
        (
            "减肥减到多少算成功？看这4个指标就够了，这4个指标的变化，才是你真正的健康减肥成功！",
            "topic-seed-02",
        ),
        ("体脂率科学下降的正确顺序？", "topic-seed-03"),
        ("减肥必看，4个容易长胖的时间点！", "topic-seed-04"),
        ("偶尔摆烂，才是长期减脂的关键！", "topic-seed-05"),
        ("决定减肥前最应该做的是什么？", "topic-seed-06"),
        ("减肥时比起掉秤，那些微小的坚持更应该被看见！", "topic-seed-07"),
        ("少吃也瘦不下来？", "topic-seed-08"),
        ("减肥体重下降变慢时，才是你真正变瘦的开始！", "topic-seed-09"),
        ("减肥一定是要饿，怎样的饿才是正确的？", "topic-seed-10"),
        ("减肥的几个真相！", "topic-seed-11"),
        ("十个易胖的小习惯，你踩中了几个？", "topic-seed-12"),
        ("减肥时是体重秤的变化重要，还是围度的变化重要？", "topic-seed-13"),
        ("减肥时想要减掉2斤的纯脂肪到底需要多长的时间？", "topic-seed-14"),
        ("减重时多久不吃东西才会开始消耗脂肪？", "topic-seed-15"),
    )
}


def classify_medical_risk(title: str) -> RiskLevel:
    """Return the conservative, deterministic production risk for a public title."""
    normalized = _risk_shadow(_require_text(title, "title"))
    if _RED_RISK.search(normalized):
        return "red"
    if _YELLOW_RISK.search(normalized):
        return "yellow"
    return "green"


def gate_for_production(
    catalog: CompleteTopicCatalog,
    rewrite: OriginalAdjacentRewrite,
    approval_id: str | None = None,
) -> ProductionGate:
    """Fail closed gate; local approval references are audit-only and never unlock yellow."""
    catalog = _validate_catalog_instance(catalog)
    validated_rewrite = validate_original_adjacent_rewrite(
        rewrite.to_dict() if isinstance(rewrite, OriginalAdjacentRewrite) else rewrite,
        catalog=catalog,
    )
    topic = _topic_by_id(catalog, validated_rewrite.source_topic_id)
    risk = classify_production_risk(topic, validated_rewrite)
    if risk == "red":
        return ProductionGate(False, risk, "red_medical_risk")
    if risk == "green":
        return ProductionGate(True, risk, "green_no_medical_approval_required")
    # A local name, registry, fingerprint, or ordinary checksum has no independently
    # verifiable trust root.  Keep an optional approval ID only as an audit reference
    # for API compatibility; an external signature-verification integration is needed
    # before yellow content can ever be authorized.
    _ = approval_id
    return ProductionGate(
        False, risk, "yellow_external_verifiable_signature_integration_required"
    )


def classify_production_risk(
    source_topic: CatalogTopic, rewrite: OriginalAdjacentRewrite
) -> RiskLevel:
    """Classify source plus every actual production-concept field at highest risk."""
    if not isinstance(source_topic, CatalogTopic) or not isinstance(
        rewrite, OriginalAdjacentRewrite
    ):
        raise CatalogExchangeError("production concept")
    fields = (
        source_topic.raw_title,
        rewrite.rewritten_title,
        rewrite.rewritten_angle,
        rewrite.sufficiently_different_reason,
        *(value for _, value in rewrite.difference_details),
    )
    risks = {classify_medical_risk(field) for field in fields}
    if "red" in risks:
        return "red"
    if "yellow" in risks:
        return "yellow"
    return "green"


def compute_medical_approval_subject_sha256(
    catalog: CompleteTopicCatalog, rewrite: OriginalAdjacentRewrite
) -> str:
    """Hash an exact source/rewrite subject for audit; it grants no authorization."""
    catalog = _validate_catalog_instance(catalog)
    validated_rewrite = validate_original_adjacent_rewrite(
        rewrite.to_dict() if isinstance(rewrite, OriginalAdjacentRewrite) else rewrite,
        catalog=catalog,
    )
    source_topic = _topic_by_id(catalog, validated_rewrite.source_topic_id)
    payload = {
        "schema": "benchmark-topic-medical-approval-subject-v1",
        "target_account": catalog.target_account,
        "source_topic": {
            "source_topic_id": source_topic.source_topic_id,
            "raw_title": source_topic.raw_title,
            "normalized_title": source_topic.normalized_title,
        },
        "rewrite": validated_rewrite.to_dict(),
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_catalog_from_topic_import(
    imported: WxChannelTopicImport,
    *,
    target_account: str,
    search_index_video_count: int | None = None,
    advertised_total: int | None = None,
) -> CompleteTopicCatalog:
    """Project Task 1's local-only records into a public-title exchange."""
    if not isinstance(imported, WxChannelTopicImport):
        raise CatalogExchangeError("topic import")
    account = _require_text(target_account, "target account")
    if advertised_total is not None:
        raise CatalogExchangeError(
            "advertised_total is ambiguous; use search_index_video_count"
        )
    search_count = _validate_search_index_video_count(search_index_video_count)
    topics_by_normalized: dict[str, CatalogTopic] = {}
    audit: list[DuplicateAudit] = []
    for record in imported.records:
        if record.title is None:
            continue
        raw_title = _require_text(record.title, "title")
        normalized_title = normalize_topic_title(raw_title)
        evidence = (_import_evidence(record.source_file, dict(record.source_evidence)),)
        existing = topics_by_normalized.get(normalized_title)
        if existing is None:
            topics_by_normalized[normalized_title] = CatalogTopic(
                source_topic_id=_topic_id(normalized_title),
                raw_title=raw_title,
                normalized_title=normalized_title,
                observation_kind="imported_record",
                source_evidence=evidence,
            )
            continue
        audit.append(
            DuplicateAudit(
                raw_title=raw_title,
                normalized_title=normalized_title,
                merged_into_topic_id=existing.source_topic_id,
                source_evidence=evidence,
            )
        )
    return _make_catalog(
        account,
        search_index_video_count=search_count,
        account_original_content_count=None,
        topics=tuple(topics_by_normalized.values()),
        duplicate_audit=tuple(audit),
        search_index_video_count_evidence=(
            None
            if search_count is None
            else {"kind": "operator_supplied_search_index_video_count"}
        ),
        account_original_content_count_evidence=None,
    )


def build_catalog_from_public_ui_observation(path: Path) -> CompleteTopicCatalog:
    """Build a conservative catalog from an audited public account-page observation.

    UI text and screenshot hashes document what was observed, but hashes alone do
    not authenticate the remote page.  The resulting catalog therefore remains
    ``is_complete=False`` even when its 88 titles match the public search count.
    """
    try:
        encoded = path.read_bytes()
        payload = json.loads(encoded.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogExchangeError("UI observation") from error
    if not isinstance(payload, dict) or set(payload) != _UI_OBSERVATION_FIELDS:
        raise CatalogExchangeError("UI observation")
    if payload["schema"] != "benchmark-public-ui-observation-v1":
        raise CatalogExchangeError("UI observation")
    account = _require_text(payload["target_account"], "UI observation")
    observed_at = _require_text(payload["observed_at"], "UI observation")
    _require_text(payload["collection_method"], "UI observation")
    if payload["bottom_reached"] is not True:
        raise CatalogExchangeError("UI observation")

    claims = payload["account_claims"]
    if not isinstance(claims, dict) or set(claims) != _UI_ACCOUNT_CLAIMS_FIELDS:
        raise CatalogExchangeError("UI observation")
    indexed_total = _validate_ui_count(claims["search_index_video_count"])
    original_total = _validate_ui_count(claims["account_original_content_count"])
    if indexed_total == 0 or original_total > indexed_total:
        raise CatalogExchangeError("UI observation")

    page_evidence = _require_list(payload["page_evidence"], "UI observation")
    if not page_evidence:
        raise CatalogExchangeError("UI observation")
    labels: set[str] = set()
    unique_totals: list[int] = []
    for item in page_evidence:
        if not isinstance(item, dict) or set(item) != _UI_PAGE_EVIDENCE_FIELDS:
            raise CatalogExchangeError("UI observation")
        label = _require_text(item["label"], "UI observation")
        if label in labels:
            raise CatalogExchangeError("UI observation")
        labels.add(label)
        unique_totals.append(_validate_ui_count(item["unique_total"]))
        _require_sha256(item["screenshot_sha256"], "UI observation")
        _require_sha256(item["text_sha256"], "UI observation")
    if (
        unique_totals != sorted(unique_totals)
        or unique_totals[-1] != indexed_total
        or page_evidence[-1]["label"] != "account-bottom"
    ):
        raise CatalogExchangeError("UI observation")

    source_sha256 = hashlib.sha256(encoded).hexdigest()
    source_file = _require_text(path.name, "UI observation")
    observed_topics = _require_list(payload["topics"], "UI observation")
    if len(observed_topics) != indexed_total:
        raise CatalogExchangeError("UI observation")
    topics: list[CatalogTopic] = []
    normalized_titles: set[str] = set()
    for expected_row, item in enumerate(observed_topics, start=1):
        if not isinstance(item, dict) or set(item) != _UI_TOPIC_FIELDS:
            raise CatalogExchangeError("UI observation")
        if item["row_number"] != expected_row:
            raise CatalogExchangeError("UI observation")
        raw_title = _require_text(item["raw_title"], "UI observation")
        normalized_title = normalize_topic_title(raw_title)
        if normalized_title in normalized_titles:
            raise CatalogExchangeError("UI observation")
        normalized_titles.add(normalized_title)
        source_evidence = _parse_evidence(
            {
                "kind": "seed_observation",
                "observed_at": observed_at,
                "source_file": source_file,
                "source_sha256": source_sha256,
                "row_numbers": [expected_row],
            }
        )
        topics.append(
            CatalogTopic(
                source_topic_id=_LEGACY_TOPIC_IDS_BY_NORMALIZED_TITLE.get(
                    normalized_title, _topic_id(normalized_title)
                ),
                raw_title=raw_title,
                normalized_title=normalized_title,
                observation_kind="seed_observation",
                source_evidence=(source_evidence,),
            )
        )
    return _make_catalog(
        account,
        search_index_video_count=indexed_total,
        account_original_content_count=original_total,
        topics=tuple(topics),
        duplicate_audit=(),
        search_index_video_count_evidence=_parse_evidence(
            {
                "kind": "search_index_video_count",
                "observed_at": observed_at,
                "source_file": source_file,
                "source_sha256": source_sha256,
            }
        ),
        account_original_content_count_evidence=_parse_evidence(
            {
                "kind": "account_original_content_count",
                "observed_at": observed_at,
                "source_file": source_file,
                "source_sha256": source_sha256,
            }
        ),
    )


def load_complete_topic_catalog(path: Path) -> CompleteTopicCatalog:
    """Load an exact-schema local exchange without accepting unsafe evidence."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogExchangeError("catalog JSON") from error
    if not isinstance(payload, dict):
        raise CatalogExchangeError("catalog schema")
    if "search_index_video_count" not in payload:
        raise CatalogExchangeError("search index video count")
    if "account_original_content_count" not in payload:
        raise CatalogExchangeError("account original content count")
    if set(payload) != _CATALOG_FIELDS:
        raise CatalogExchangeError("catalog schema")
    if payload["schema"] != SCHEMA:
        raise CatalogExchangeError("catalog schema")
    topics = tuple(
        _parse_topic(value) for value in _require_list(payload["topics"], "topics")
    )
    audit = tuple(
        _parse_duplicate_audit(value)
        for value in _require_list(payload["duplicate_audit"], "duplicate audit")
    )
    catalog = _make_catalog(
        _require_text(payload["target_account"], "target account"),
        search_index_video_count=_validate_search_index_video_count(
            payload["search_index_video_count"]
        ),
        account_original_content_count=_validate_account_original_content_count(
            payload["account_original_content_count"]
        ),
        topics=topics,
        duplicate_audit=audit,
        search_index_video_count_evidence=(
            None
            if payload["search_index_video_count_evidence"] is None
            else _parse_evidence(payload["search_index_video_count_evidence"])
        ),
        account_original_content_count_evidence=(
            None
            if payload["account_original_content_count_evidence"] is None
            else _parse_evidence(payload["account_original_content_count_evidence"])
        ),
        supplied_collected_count=_validate_collected_count(payload["collected_count"]),
        claimed_complete=payload["is_complete"],
    )
    return catalog


def validate_original_adjacent_rewrite(
    value: Mapping[str, Any], *, catalog: CompleteTopicCatalog
) -> OriginalAdjacentRewrite:
    """Validate the record that documents a non-copying rewrite decision."""
    catalog = _validate_catalog_instance(catalog)
    if not isinstance(value, Mapping) or set(value) != _REWRITE_FIELDS:
        raise CatalogExchangeError("rewrite schema")
    source_topic_id = _require_text(value["source_topic_id"], "source topic id")
    source_topic = _topic_by_id(catalog, source_topic_id)
    angle = _require_substantive_text(value["rewritten_angle"], "rewritten angle")
    rewritten_title = _require_text(value["rewritten_title"], "rewritten title")
    reason = _require_substantive_text(
        value["sufficiently_different_reason"], "difference reason"
    )
    difference_details = _parse_difference_details(value["difference_details"])
    if normalize_topic_title(
        rewritten_title
    ) == source_topic.normalized_title or _reuses_source_copy(
        source_topic.raw_title,
        (
            rewritten_title,
            angle,
            reason,
            *difference_details.values(),
        ),
    ):
        raise CatalogExchangeError("rewritten title")
    prohibited = _require_list(
        value["prohibited_similarities"], "prohibited similarities"
    )
    if not all(isinstance(item, str) for item in prohibited):
        raise CatalogExchangeError("prohibited similarities")
    if set(prohibited) != _PROHIBITED_SIMILARITIES:
        raise CatalogExchangeError("prohibited similarities")
    return OriginalAdjacentRewrite(
        source_topic_id=source_topic_id,
        rewritten_angle=angle,
        rewritten_title=rewritten_title,
        sufficiently_different_reason=reason,
        difference_details=tuple(sorted(difference_details.items())),
        prohibited_similarities=tuple(sorted(prohibited)),
    )


def _make_catalog(
    account: str,
    *,
    search_index_video_count: int | None,
    account_original_content_count: int | None,
    topics: tuple[CatalogTopic, ...],
    duplicate_audit: tuple[DuplicateAudit, ...],
    search_index_video_count_evidence: dict[str, object] | None,
    account_original_content_count_evidence: dict[str, object] | None,
    supplied_collected_count: int | None = None,
    claimed_complete: object = False,
) -> CompleteTopicCatalog:
    if type(claimed_complete) is not bool:
        raise CatalogExchangeError("complete")
    search_index_video_count = _validate_search_index_video_count(
        search_index_video_count
    )
    account_original_content_count = _validate_account_original_content_count(
        account_original_content_count
    )
    normalized_titles = [topic.normalized_title for topic in topics]
    topic_ids = [topic.source_topic_id for topic in topics]
    if len(normalized_titles) != len(set(normalized_titles)) or len(topic_ids) != len(
        set(topic_ids)
    ):
        raise CatalogExchangeError("duplicate topic")
    for topic in topics:
        _validate_topic(topic)
    topics_by_id = {topic.source_topic_id: topic for topic in topics}
    for item in duplicate_audit:
        _validate_audit(item, topics_by_id)
    collected_count = len(topics)
    if (
        supplied_collected_count is not None
        and supplied_collected_count != collected_count
    ):
        raise CatalogExchangeError("collected count")
    _validate_count_claim(
        search_index_video_count,
        search_index_video_count_evidence,
        "search index video count",
        {"search_index_video_count", "operator_supplied_search_index_video_count"},
    )
    _validate_count_claim(
        account_original_content_count,
        account_original_content_count_evidence,
        "account original content count",
        {"account_original_content_count"},
    )
    if (
        search_index_video_count is not None
        and account_original_content_count is not None
        and account_original_content_count > search_index_video_count
    ):
        raise CatalogExchangeError("account original content count")
    proven_complete = (
        search_index_video_count is not None
        and collected_count > 0
        and collected_count == search_index_video_count
        and search_index_video_count_evidence is not None
        and search_index_video_count_evidence.get("kind")
        == "search_index_video_count"
        and all(
            topic.observation_kind == "imported_record"
            and _has_verifiable_local_import_evidence(topic.source_evidence)
            for topic in topics
        )
        and _topic_provenance_is_unique(topics)
    )
    if claimed_complete and not proven_complete:
        raise CatalogExchangeError("complete")
    return CompleteTopicCatalog(
        target_account=account,
        search_index_video_count=search_index_video_count,
        search_index_video_count_evidence=search_index_video_count_evidence,
        account_original_content_count=account_original_content_count,
        account_original_content_count_evidence=account_original_content_count_evidence,
        collected_count=collected_count,
        is_complete=proven_complete and claimed_complete,
        topics=topics,
        duplicate_audit=duplicate_audit,
    )


def _parse_topic(value: object) -> CatalogTopic:
    if not isinstance(value, dict) or set(value) != _TOPIC_FIELDS:
        raise CatalogExchangeError("topic schema")
    evidence = tuple(
        _parse_evidence(item)
        for item in _require_list(value["source_evidence"], "evidence")
    )
    topic = CatalogTopic(
        source_topic_id=_require_text(value["source_topic_id"], "source topic id"),
        raw_title=_require_text(value["raw_title"], "raw title"),
        normalized_title=_require_text(value["normalized_title"], "normalized title"),
        observation_kind=value["observation_kind"],
        source_evidence=evidence,
    )
    _validate_topic(topic)
    return topic


def _parse_duplicate_audit(value: object) -> DuplicateAudit:
    if not isinstance(value, dict) or set(value) != _AUDIT_FIELDS:
        raise CatalogExchangeError("duplicate audit")
    return DuplicateAudit(
        raw_title=_require_text(value["raw_title"], "raw title"),
        normalized_title=_require_text(value["normalized_title"], "normalized title"),
        merged_into_topic_id=_require_text(
            value["merged_into_topic_id"], "merged topic id"
        ),
        source_evidence=tuple(
            _parse_evidence(item)
            for item in _require_list(value["source_evidence"], "evidence")
        ),
    )


def _parse_evidence(value: object) -> dict[str, object]:
    if (
        not isinstance(value, dict)
        or set(value) - _EVIDENCE_FIELDS
        or "kind" not in value
    ):
        raise CatalogExchangeError("evidence")
    parsed: dict[str, object] = {"kind": _require_text(value["kind"], "evidence")}
    for key in ("source_file", "source_sha256", "export_format", "observed_at"):
        if key in value:
            parsed[key] = _require_text(value[key], "evidence")
    if "row_numbers" in value:
        rows = _require_list(value["row_numbers"], "evidence")
        if (
            not rows
            or not all(type(row) is int and row > 0 for row in rows)
            or len(rows) != len(set(rows))
        ):
            raise CatalogExchangeError("evidence")
        parsed["row_numbers"] = rows
    if parsed["kind"] == "local_wx_channel_import":
        _validate_local_import_evidence(parsed)
    elif parsed["kind"] == "seed_observation":
        if "observed_at" not in parsed:
            raise CatalogExchangeError("evidence")
    elif parsed["kind"] not in {
        "search_index_video_count",
        "operator_supplied_search_index_video_count",
        "account_original_content_count",
    }:
        raise CatalogExchangeError("evidence")
    if any(
        contains_media_location(item)
        for item in parsed.values()
        if isinstance(item, str)
    ):
        raise CatalogExchangeError("evidence")
    return parsed


def _validate_topic(topic: CatalogTopic) -> None:
    if topic.observation_kind not in {"seed_observation", "imported_record"}:
        raise CatalogExchangeError("observation kind")
    if topic.normalized_title != normalize_topic_title(topic.raw_title):
        raise CatalogExchangeError("normalized title")
    if re.fullmatch(r"topic-[a-z0-9-]{1,64}", topic.source_topic_id) is None:
        raise CatalogExchangeError("source topic id")
    if not topic.source_evidence:
        raise CatalogExchangeError("evidence")
    if (
        topic.observation_kind == "imported_record"
        and not _has_verifiable_local_import_evidence(topic.source_evidence)
    ):
        raise CatalogExchangeError("evidence")


def _validate_audit(
    item: DuplicateAudit, topics_by_id: Mapping[str, CatalogTopic]
) -> None:
    if item.normalized_title != normalize_topic_title(item.raw_title):
        raise CatalogExchangeError("duplicate audit")
    target = topics_by_id.get(item.merged_into_topic_id)
    if (
        target is None
        or target.normalized_title != item.normalized_title
        or not _has_verifiable_local_import_evidence(item.source_evidence)
    ):
        raise CatalogExchangeError("duplicate audit")


def _import_evidence(
    source_file: str, evidence: Mapping[str, object]
) -> dict[str, object]:
    value: dict[str, object] = {
        "kind": "local_wx_channel_import",
        "source_file": _require_text(source_file, "source file"),
    }
    for key in ("source_sha256", "export_format", "row_numbers"):
        if key in evidence:
            value[key] = evidence[key]
    if isinstance(value.get("row_numbers"), tuple):
        value["row_numbers"] = list(value["row_numbers"])
    return _parse_evidence(value)


def _topic_id(normalized_title: str) -> str:
    digest = hashlib.sha256(
        f"public-topic-v1:{normalized_title}".encode("utf-8")
    ).hexdigest()
    return f"topic-{digest[:24]}"


def _risk_shadow(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKC", value).casefold()
        if _is_risk_scan_character(character)
    )


def _is_risk_scan_character(character: str) -> bool:
    """Keep only ASCII alphanumerics and Han characters after NFKC normalization."""
    return (
        (character.isascii() and character.isalnum())
        or 0x3400 <= ord(character) <= 0x4DBF
        or 0x4E00 <= ord(character) <= 0x9FFF
        or 0xF900 <= ord(character) <= 0xFAFF
    )


def _validate_local_import_evidence(evidence: Mapping[str, object]) -> None:
    required = {"kind", "source_file", "source_sha256", "export_format", "row_numbers"}
    if not required <= set(evidence):
        raise CatalogExchangeError("evidence")
    source_file = evidence["source_file"]
    source_sha256 = evidence["source_sha256"]
    export_format = evidence["export_format"]
    row_numbers = evidence["row_numbers"]
    if (
        not isinstance(source_file, str)
        or Path(source_file).name != source_file
        or re.fullmatch(r"[0-9a-f]{64}", str(source_sha256).casefold()) is None
        or export_format not in {"json", "csv", "txt"}
        or not isinstance(row_numbers, list)
        or not row_numbers
        or not all(type(row) is int and row > 0 for row in row_numbers)
        or len(row_numbers) != len(set(row_numbers))
    ):
        raise CatalogExchangeError("evidence")


def _has_verifiable_local_import_evidence(
    evidence: tuple[dict[str, object], ...],
) -> bool:
    try:
        if not evidence:
            return False
        for item in evidence:
            if item.get("kind") != "local_wx_channel_import":
                return False
            _validate_local_import_evidence(item)
    except CatalogExchangeError:
        return False
    return True


def _topic_provenance_is_unique(topics: tuple[CatalogTopic, ...]) -> bool:
    references: set[tuple[str, int]] = set()
    for topic in topics:
        for evidence in topic.source_evidence:
            source_sha256 = evidence.get("source_sha256")
            row_numbers = evidence.get("row_numbers")
            if not isinstance(source_sha256, str) or not isinstance(row_numbers, list):
                return False
            for row_number in row_numbers:
                reference = (source_sha256, row_number)
                if reference in references:
                    return False
                references.add(reference)
    return True


def _topic_by_id(catalog: CompleteTopicCatalog, source_topic_id: str) -> CatalogTopic:
    if not isinstance(catalog, CompleteTopicCatalog):
        raise CatalogExchangeError("catalog")
    for topic in catalog.topics:
        if topic.source_topic_id == source_topic_id:
            return topic
    raise CatalogExchangeError("source topic id")


def _validate_catalog_instance(catalog: CompleteTopicCatalog) -> CompleteTopicCatalog:
    if type(catalog) is not CompleteTopicCatalog:
        raise CatalogExchangeError("catalog")
    return _make_catalog(
        catalog.target_account,
        search_index_video_count=catalog.search_index_video_count,
        account_original_content_count=catalog.account_original_content_count,
        topics=catalog.topics,
        duplicate_audit=catalog.duplicate_audit,
        search_index_video_count_evidence=catalog.search_index_video_count_evidence,
        account_original_content_count_evidence=(
            catalog.account_original_content_count_evidence
        ),
        supplied_collected_count=catalog.collected_count,
        claimed_complete=catalog.is_complete,
    )


def _parse_difference_details(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) != _DIFFERENCE_FIELDS:
        raise CatalogExchangeError("difference")
    return {
        field: _require_substantive_text(value[field], "difference")
        for field in _DIFFERENCE_FIELDS
    }


def _require_substantive_text(value: object, field: str) -> str:
    text = _require_text(value, field)
    if len(normalize_topic_title(text)) < 12:
        raise CatalogExchangeError(field)
    return text


def _longest_common_substring(left: str, right: str) -> int:
    previous = [0] * (len(right) + 1)
    longest = 0
    for left_character in left:
        current = [0]
        for index, right_character in enumerate(right, start=1):
            length = previous[index - 1] + 1 if left_character == right_character else 0
            current.append(length)
            longest = max(longest, length)
        previous = current
    return longest


def _reuses_source_copy(source_title: str, production_fields: tuple[str, ...]) -> bool:
    source = _risk_shadow(source_title)
    if not source:
        return False
    if len(source) < 12:
        return any(
            _is_short_title_near_copy(source, _risk_shadow(field))
            for field in production_fields
        )
    structural_matches = 0
    for field in production_fields:
        candidate = _risk_shadow(field)
        if not candidate:
            continue
        sequence_ratio = SequenceMatcher(a=source, b=candidate, autojunk=False).ratio()
        ngram_coverage = _source_ngram_coverage(source, candidate, size=3)
        lcs_source_coverage = _source_subsequence_coverage(source, candidate)
        length_similarity = min(len(source), len(candidate)) / max(
            len(source), len(candidate)
        )
        # Padding cannot hide 75% source coverage.  For near-equal-length long
        # titles, 60% ordered coverage also preserves too much of the same skeleton;
        # short titles use the separately calibrated branch above.
        if (
            sequence_ratio >= 0.84
            or ngram_coverage >= 0.78
            or lcs_source_coverage >= 0.75
            or (length_similarity >= 0.90 and lcs_source_coverage >= 0.60)
        ):
            return True
        if sequence_ratio >= 0.45 and ngram_coverage >= 0.45:
            structural_matches += 1
    return structural_matches >= 2


def _is_short_title_near_copy(source: str, candidate: str) -> bool:
    """Reject near copies of short titles without treating a distinct angle as copied."""
    if not candidate:
        return False
    lcs_source_coverage = _source_subsequence_coverage(source, candidate)
    length_similarity = min(len(source), len(candidate)) / max(
        len(source), len(candidate)
    )
    # Seven characters provide enough signal for asymmetric source coverage.
    # Short titles use a higher near-length boundary than long titles because
    # common characters otherwise account for a larger share of the score.
    if len(source) >= 7 and (
        lcs_source_coverage >= 0.75
        or (length_similarity >= 0.90 and lcs_source_coverage >= 0.65)
    ):
        return True
    sequence_ratio = SequenceMatcher(a=source, b=candidate, autojunk=False).ratio()
    character_overlap = _source_character_overlap(source, candidate)
    token_size = 2 if len(source) >= 4 else 1
    token_coverage = _source_ngram_coverage(source, candidate, size=token_size)
    if len(source) < 8:
        sequence_threshold = 0.86
        character_threshold = 0.90
    else:
        sequence_threshold = 0.82
        character_threshold = 0.80
    return (
        sequence_ratio >= sequence_threshold
        and character_overlap >= character_threshold
    ) or (token_coverage >= 0.80 and character_overlap >= 0.88)


def _source_character_overlap(source: str, candidate: str) -> float:
    """Return the multiset share of source characters retained by a candidate."""
    return sum(
        min(source.count(character), candidate.count(character))
        for character in set(source)
    ) / len(source)


def _source_subsequence_coverage(source: str, candidate: str) -> float:
    """Return source coverage by the longest common character subsequence."""
    previous = [0] * (len(candidate) + 1)
    for source_character in source:
        current = [0]
        for index, candidate_character in enumerate(candidate, start=1):
            if source_character == candidate_character:
                current.append(previous[index - 1] + 1)
            else:
                current.append(max(previous[index], current[-1]))
        previous = current
    return previous[-1] / len(source)


def _source_ngram_coverage(source: str, candidate: str, *, size: int) -> float:
    if len(source) < size:
        return 0.0
    source_ngrams = {
        source[index : index + size] for index in range(len(source) - size + 1)
    }
    candidate_ngrams = {
        candidate[index : index + size] for index in range(len(candidate) - size + 1)
    }
    return len(source_ngrams & candidate_ngrams) / len(source_ngrams)


def _require_text(value: object, field: str) -> str:
    if not _is_nonempty_text(value):
        raise CatalogExchangeError(field)
    assert isinstance(value, str)
    if contains_media_location(value):
        raise CatalogExchangeError(field)
    return value.strip()


def _is_nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_list(value: object, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise CatalogExchangeError(field)
    return value


def _validate_search_index_video_count(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("search index video count")
    return value


def _validate_account_original_content_count(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("account original content count")
    return value


def _validate_count_claim(
    count: int | None,
    evidence: dict[str, object] | None,
    field: str,
    allowed_kinds: set[str],
) -> None:
    if count is None:
        if evidence is not None:
            raise CatalogExchangeError(field)
        return
    if evidence is None or evidence.get("kind") not in allowed_kinds:
        raise CatalogExchangeError(field)
    if evidence["kind"] in {
        "search_index_video_count",
        "account_original_content_count",
    } and not {"observed_at", "source_file", "source_sha256"} <= set(evidence):
        raise CatalogExchangeError(field)


def _validate_collected_count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("collected count")
    return value


def _validate_ui_count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("UI observation")
    return value


def _require_sha256(value: object, field: str) -> str:
    text = _require_text(value, field).casefold()
    if re.fullmatch(r"[0-9a-f]{64}", text) is None:
        raise CatalogExchangeError(field)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate or copy a local public topic catalog."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate = subcommands.add_parser("validate")
    validate.add_argument("catalog", type=Path)
    seed = subcommands.add_parser("seed")
    seed.add_argument("--output", type=Path, required=True)
    from_import = subcommands.add_parser("from-import")
    from_import.add_argument("export", type=Path)
    from_import.add_argument("--target-account", required=True)
    from_import.add_argument("--search-index-video-count", type=int)
    from_import.add_argument("--advertised-total", type=int, help=argparse.SUPPRESS)
    from_import.add_argument("--output", type=Path, required=True)
    from_ui = subcommands.add_parser("from-ui-observation")
    from_ui.add_argument("observation", type=Path)
    from_ui.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "from-import":
            if args.advertised_total is not None:
                parser.error(
                    "--advertised-total is ambiguous; use --search-index-video-count"
                )
            catalog = build_catalog_from_topic_import(
                import_wx_channel_topic_export(args.export),
                target_account=args.target_account,
                search_index_video_count=args.search_index_video_count,
            )
            args.output.write_text(catalog.to_json() + "\n", encoding="utf-8")
        elif args.command == "from-ui-observation":
            catalog = build_catalog_from_public_ui_observation(args.observation)
            args.output.write_text(catalog.to_json() + "\n", encoding="utf-8")
        else:
            source = args.catalog if args.command == "validate" else SEED_PATH
            catalog = load_complete_topic_catalog(source)
            if args.command == "seed":
                args.output.write_text(catalog.to_json() + "\n", encoding="utf-8")
            else:
                print(catalog.to_json())
    except (CatalogExchangeError, WxChannelTopicImportError, OSError, UnicodeError):
        sys.stderr.write("error: invalid catalog exchange\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
