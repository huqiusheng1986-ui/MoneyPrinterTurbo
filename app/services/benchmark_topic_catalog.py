"""Load and rank public, non-media benchmark topic metadata."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


_SCHEMA = "benchmark-topic-catalog-v1"
_CATALOG_FIELDS = frozenset({"schema", "topics"})
_TOPIC_FIELDS = frozenset(
    {
        "title",
        "duration",
        "public_metric",
        "abstract_topic",
        "source_label",
        "observed_at",
    }
)
MEDICATION_VOCABULARY = frozenset({"吃药", "停药", "用药", "服药", "药物", "处方", "药方"})
_MEDIA_LOCATION = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://"
    r"|(?<![A-Za-z0-9:])//[^\s]+"
    r"|(?<![A-Za-z0-9.-])www\."
    r"|(?<![A-Za-z0-9+.-])data:[^,\s]*,"
    r")",
    re.IGNORECASE,
)
_RED_RISK = re.compile(
    r"(?:吃药|停药|用药|服药|药物|处方|药方|诊断|治疗|疗效|治愈|一招见效|快速减重|快速减肥|黄金(?:减脂|减重|减肥)期|(?:减脂|减重|减肥).{0,6}黄金期|\d+天(?:瘦|减)|(?:保证|承诺).{0,24}(?:有效|见效|疗效|治愈|治疗|恢复|改善|减重|减肥|瘦)|(?:有效|见效|疗效|治愈|治疗|恢复|改善|减重|减肥|瘦).{0,24}(?:保证|承诺))",
    re.IGNORECASE,
)


class CatalogValidationError(ValueError):
    """Raised when a catalog is not safe public topic metadata."""


@dataclass(frozen=True, slots=True)
class BenchmarkTopic:
    title: str
    duration: str
    duration_seconds: int
    public_metric: int | float
    abstract_topic: str
    source_label: str
    observed_at: datetime
    risk_flags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BenchmarkCatalog:
    schema: str
    topics: tuple[BenchmarkTopic, ...]


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogValidationError(field)
    if contains_media_location(value):
        raise CatalogValidationError("media URL")
    return value.strip()


def contains_media_location(value: str) -> bool:
    """Detect media locations after removing Unicode format-control evasion."""
    return _MEDIA_LOCATION.search(_media_safety_shadow(value)) is not None


def _media_safety_shadow(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character) not in {"Cc", "Cf"}
    )


def _require_number(value: Any, field: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CatalogValidationError(field)
    if not math.isfinite(value) or value < 0:
        raise CatalogValidationError(field)
    return value


def _parse_duration(value: Any) -> tuple[str, int]:
    duration = _require_text(value, "duration")
    match = re.fullmatch(r"(\d{2}):(\d{2})", duration)
    if match is None:
        raise CatalogValidationError("duration")
    minutes, seconds = (int(part) for part in match.groups())
    if seconds >= 60:
        raise CatalogValidationError("duration")
    return duration, minutes * 60 + seconds


def _parse_timestamp(value: Any) -> datetime:
    timestamp = _require_text(value, "observed_at")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise CatalogValidationError("observed_at") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CatalogValidationError("observed_at")
    return parsed


def _normalize_title(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def _canonicalize_risk_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if not _is_ignored_for_risk(character)
    )


def _is_ignored_for_risk(character: str) -> bool:
    category = unicodedata.category(character)
    codepoint = ord(character)
    return (
        character.isspace()
        or category[0] in {"P", "Z"}
        or category in {"Cc", "Cf"}
        or codepoint in {0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFEFF, 0xFFA0}
        or 0x180B <= codepoint <= 0x180F
        or 0xFE00 <= codepoint <= 0xFE0F
        or 0xFFF0 <= codepoint <= 0xFFF8
        or 0x1BCA0 <= codepoint <= 0x1BCA3
        or 0x1D173 <= codepoint <= 0x1D17A
        or 0xE0000 <= codepoint <= 0xE0FFF
    )


def classify_benchmark_risk(title: str, abstract_topic: str) -> tuple[str, ...]:
    """Classify red-risk topic wording from the source fields, never caller flags."""
    if _RED_RISK.search(_canonicalize_risk_text(f"{title}\n{abstract_topic}")):
        return ("medical_red_risk",)
    return ()


def _parse_topic(value: Any) -> BenchmarkTopic:
    if not isinstance(value, dict) or set(value) != _TOPIC_FIELDS:
        raise CatalogValidationError("topic schema")
    title = _require_text(value["title"], "title")
    abstract_topic = _require_text(value["abstract_topic"], "abstract_topic")
    duration, duration_seconds = _parse_duration(value["duration"])
    return BenchmarkTopic(
        title=title,
        duration=duration,
        duration_seconds=duration_seconds,
        public_metric=_require_number(value["public_metric"], "public_metric"),
        abstract_topic=abstract_topic,
        source_label=_require_text(value["source_label"], "source_label"),
        observed_at=_parse_timestamp(value["observed_at"]),
        risk_flags=classify_benchmark_risk(title, abstract_topic),
    )


def load_benchmark_catalog(path: Path) -> BenchmarkCatalog:
    """Read one exact-schema catalog without admitting URLs or duplicate topics."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogValidationError("catalog JSON") from error
    if not isinstance(payload, dict) or set(payload) != _CATALOG_FIELDS:
        raise CatalogValidationError("catalog schema")
    if payload.get("schema") != _SCHEMA:
        raise CatalogValidationError("schema")
    if not isinstance(payload.get("topics"), list):
        raise CatalogValidationError("topics")

    topics = tuple(_parse_topic(topic) for topic in payload["topics"])
    normalized_titles = [_normalize_title(topic.title) for topic in topics]
    if len(normalized_titles) != len(set(normalized_titles)):
        raise CatalogValidationError("duplicate normalized title")
    return BenchmarkCatalog(schema=_SCHEMA, topics=topics)


def rank_topics(catalog: BenchmarkCatalog) -> tuple[BenchmarkTopic, ...]:
    """Return safe topics in stable public-metric order; no metric meaning is inferred."""
    safe_topics = (
        topic
        for topic in catalog.topics
        if not classify_benchmark_risk(topic.title, topic.abstract_topic)
    )
    return tuple(
        sorted(
            safe_topics,
            key=lambda topic: (-topic.public_metric, _normalize_title(topic.title)),
        )
    )
