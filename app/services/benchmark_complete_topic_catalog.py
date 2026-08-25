"""Offline catalog exchange and production gate for public topic observations.

The exchange deliberately retains only public titles and an allow-listed audit
trail from :mod:`wx_channel_topic_import`.  It never stores media, scripts,
transcripts, thumbnails, credentials, or target-brand assets.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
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


SCHEMA = "benchmark-complete-topic-catalog-v1"
SEED_PATH = (
    Path(__file__).parents[2]
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)
_CATALOG_FIELDS = frozenset(
    {
        "schema",
        "target_account",
        "advertised_total",
        "advertised_total_evidence",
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
    {"kind", "source_file", "source_sha256", "export_format", "row_numbers", "observed_at"}
)
_REWRITE_FIELDS = frozenset(
    {
        "source_topic_id",
        "rewritten_angle",
        "rewritten_title",
        "sufficiently_different_reason",
        "prohibited_similarities",
    }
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
    advertised_total: int | None
    advertised_total_evidence: dict[str, object] | None
    collected_count: int
    is_complete: bool
    topics: tuple[CatalogTopic, ...]
    duplicate_audit: tuple[DuplicateAudit, ...]
    schema: str = SCHEMA

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "target_account": self.target_account,
            "advertised_total": self.advertised_total,
            "advertised_total_evidence": (
                None
                if self.advertised_total_evidence is None
                else dict(self.advertised_total_evidence)
            ),
            "collected_count": self.collected_count,
            "is_complete": self.is_complete,
            "topics": [topic.to_dict() for topic in self.topics],
            "duplicate_audit": [item.to_dict() for item in self.duplicate_audit],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2)


@dataclass(frozen=True, slots=True)
class MedicalApproval:
    topic_id: str
    reviewer_name: str
    approved_risk: RiskLevel = "yellow"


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
    prohibited_similarities: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "source_topic_id": self.source_topic_id,
            "rewritten_angle": self.rewritten_angle,
            "rewritten_title": self.rewritten_title,
            "sufficiently_different_reason": self.sufficiently_different_reason,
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


def classify_medical_risk(title: str) -> RiskLevel:
    """Return the conservative, deterministic production risk for a public title."""
    normalized = _risk_shadow(_require_text(title, "title"))
    if _RED_RISK.search(normalized):
        return "red"
    if _YELLOW_RISK.search(normalized):
        return "yellow"
    return "green"


def gate_for_production(
    title: str, approval: MedicalApproval | None = None, *, topic_id: str | None = None
) -> ProductionGate:
    """Fail closed: red never proceeds; yellow needs a named matching approval."""
    risk = classify_medical_risk(title)
    if risk == "red":
        return ProductionGate(False, risk, "red_medical_risk")
    if risk == "green":
        return ProductionGate(True, risk, "green_no_medical_approval_required")
    if (
        approval is None
        or not _is_nonempty_text(approval.topic_id)
        or not _is_nonempty_text(approval.reviewer_name)
        or approval.approved_risk != "yellow"
        or topic_id is None
        or approval.topic_id != topic_id
    ):
        return ProductionGate(False, risk, "yellow_named_medical_approval_required")
    return ProductionGate(True, risk, "yellow_named_medical_approval")


def build_catalog_from_topic_import(
    imported: WxChannelTopicImport,
    *,
    target_account: str,
    advertised_total: int | None = None,
) -> CompleteTopicCatalog:
    """Project Task 1's local-only records into a public-title exchange."""
    if not isinstance(imported, WxChannelTopicImport):
        raise CatalogExchangeError("topic import")
    account = _require_text(target_account, "target account")
    advertised = _validate_advertised_total(advertised_total)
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
        advertised,
        tuple(topics_by_normalized.values()),
        tuple(audit),
        advertised_total_evidence=(
            None if advertised is None else {"kind": "account_page_claim"}
        ),
    )


def load_complete_topic_catalog(path: Path) -> CompleteTopicCatalog:
    """Load an exact-schema local exchange without accepting unsafe evidence."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogExchangeError("catalog JSON") from error
    if not isinstance(payload, dict) or set(payload) != _CATALOG_FIELDS:
        raise CatalogExchangeError("catalog schema")
    if payload["schema"] != SCHEMA:
        raise CatalogExchangeError("catalog schema")
    topics = tuple(_parse_topic(value) for value in _require_list(payload["topics"], "topics"))
    audit = tuple(
        _parse_duplicate_audit(value)
        for value in _require_list(payload["duplicate_audit"], "duplicate audit")
    )
    catalog = _make_catalog(
        _require_text(payload["target_account"], "target account"),
        _validate_advertised_total(payload["advertised_total"]),
        topics,
        audit,
        advertised_total_evidence=(
            None
            if payload["advertised_total_evidence"] is None
            else _parse_evidence(payload["advertised_total_evidence"])
        ),
        supplied_collected_count=_validate_collected_count(payload["collected_count"]),
        claimed_complete=payload["is_complete"],
    )
    return catalog


def validate_original_adjacent_rewrite(
    value: Mapping[str, Any], *, source_raw_title: str
) -> OriginalAdjacentRewrite:
    """Validate the record that documents a non-copying rewrite decision."""
    if not isinstance(value, Mapping) or set(value) != _REWRITE_FIELDS:
        raise CatalogExchangeError("rewrite schema")
    source_topic_id = _require_text(value["source_topic_id"], "source topic id")
    angle = _require_text(value["rewritten_angle"], "rewritten angle")
    rewritten_title = _require_text(value["rewritten_title"], "rewritten title")
    reason = _require_text(value["sufficiently_different_reason"], "difference reason")
    if normalize_topic_title(rewritten_title) == normalize_topic_title(source_raw_title):
        raise CatalogExchangeError("rewritten title")
    prohibited = _require_list(value["prohibited_similarities"], "prohibited similarities")
    if not all(isinstance(item, str) for item in prohibited):
        raise CatalogExchangeError("prohibited similarities")
    if set(prohibited) != _PROHIBITED_SIMILARITIES:
        raise CatalogExchangeError("prohibited similarities")
    return OriginalAdjacentRewrite(
        source_topic_id=source_topic_id,
        rewritten_angle=angle,
        rewritten_title=rewritten_title,
        sufficiently_different_reason=reason,
        prohibited_similarities=tuple(sorted(prohibited)),
    )


def _make_catalog(
    account: str,
    advertised_total: int | None,
    topics: tuple[CatalogTopic, ...],
    duplicate_audit: tuple[DuplicateAudit, ...],
    *,
    advertised_total_evidence: dict[str, object] | None,
    supplied_collected_count: int | None = None,
    claimed_complete: object = False,
) -> CompleteTopicCatalog:
    if type(claimed_complete) is not bool:
        raise CatalogExchangeError("complete")
    normalized_titles = [topic.normalized_title for topic in topics]
    topic_ids = [topic.source_topic_id for topic in topics]
    if len(normalized_titles) != len(set(normalized_titles)) or len(topic_ids) != len(set(topic_ids)):
        raise CatalogExchangeError("duplicate topic")
    for topic in topics:
        _validate_topic(topic)
    for item in duplicate_audit:
        _validate_audit(item, set(topic_ids))
    collected_count = len(topics)
    if supplied_collected_count is not None and supplied_collected_count != collected_count:
        raise CatalogExchangeError("collected count")
    if advertised_total is None:
        if advertised_total_evidence is not None:
            raise CatalogExchangeError("advertised total evidence")
    elif (
        advertised_total_evidence is None
        or advertised_total_evidence.get("kind") != "account_page_claim"
    ):
        raise CatalogExchangeError("advertised total evidence")
    proven_complete = (
        advertised_total is not None
        and collected_count > 0
        and collected_count == advertised_total
        and all(
            topic.observation_kind == "imported_record"
            and topic.source_evidence
            and all(item.get("kind") == "local_wx_channel_import" for item in topic.source_evidence)
            for topic in topics
        )
    )
    if claimed_complete and not proven_complete:
        raise CatalogExchangeError("complete")
    return CompleteTopicCatalog(
        target_account=account,
        advertised_total=advertised_total,
        advertised_total_evidence=advertised_total_evidence,
        collected_count=collected_count,
        is_complete=proven_complete and claimed_complete,
        topics=topics,
        duplicate_audit=duplicate_audit,
    )


def _parse_topic(value: object) -> CatalogTopic:
    if not isinstance(value, dict) or set(value) != _TOPIC_FIELDS:
        raise CatalogExchangeError("topic schema")
    evidence = tuple(_parse_evidence(item) for item in _require_list(value["source_evidence"], "evidence"))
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
        merged_into_topic_id=_require_text(value["merged_into_topic_id"], "merged topic id"),
        source_evidence=tuple(
            _parse_evidence(item)
            for item in _require_list(value["source_evidence"], "evidence")
        ),
    )


def _parse_evidence(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) - _EVIDENCE_FIELDS or "kind" not in value:
        raise CatalogExchangeError("evidence")
    parsed: dict[str, object] = {"kind": _require_text(value["kind"], "evidence")}
    for key in ("source_file", "source_sha256", "export_format", "observed_at"):
        if key in value:
            parsed[key] = _require_text(value[key], "evidence")
    if "row_numbers" in value:
        rows = _require_list(value["row_numbers"], "evidence")
        if not all(type(row) is int and row > 0 for row in rows):
            raise CatalogExchangeError("evidence")
        parsed["row_numbers"] = rows
    if any(contains_media_location(item) for item in parsed.values() if isinstance(item, str)):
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


def _validate_audit(item: DuplicateAudit, topic_ids: set[str]) -> None:
    if item.normalized_title != normalize_topic_title(item.raw_title):
        raise CatalogExchangeError("duplicate audit")
    if item.merged_into_topic_id not in topic_ids or not item.source_evidence:
        raise CatalogExchangeError("duplicate audit")


def _import_evidence(source_file: str, evidence: Mapping[str, object]) -> dict[str, object]:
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
    digest = hashlib.sha256(f"public-topic-v1:{normalized_title}".encode("utf-8")).hexdigest()
    return f"topic-{digest[:24]}"


def _risk_shadow(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKC", value).casefold()
        if not character.isspace() and unicodedata.category(character) not in {"Cc", "Cf"}
    )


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


def _validate_advertised_total(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("advertised total")
    return value


def _validate_collected_count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise CatalogExchangeError("collected count")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate or copy a local public topic catalog.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate = subcommands.add_parser("validate")
    validate.add_argument("catalog", type=Path)
    seed = subcommands.add_parser("seed")
    seed.add_argument("--output", type=Path, required=True)
    from_import = subcommands.add_parser("from-import")
    from_import.add_argument("export", type=Path)
    from_import.add_argument("--target-account", required=True)
    from_import.add_argument("--advertised-total", type=int)
    from_import.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "from-import":
            catalog = build_catalog_from_topic_import(
                import_wx_channel_topic_export(args.export),
                target_account=args.target_account,
                advertised_total=args.advertised_total,
            )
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
