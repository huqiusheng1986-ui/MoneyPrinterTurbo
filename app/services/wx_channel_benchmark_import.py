"""Offline, fail-closed import of sanitized local ``wx_channel`` exports.

This module deliberately has no client, subprocess, or network dependency.
It accepts only an explicit JSON or CSV file and emits a narrow public-metadata
projection suitable for the benchmark topic catalog.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
from typing import Any, Iterable, Mapping
import unicodedata
from urllib.parse import urlparse

from app.services.benchmark_topic_catalog import (
    BenchmarkCatalog,
    BenchmarkTopic,
    CatalogValidationError,
    contains_media_location,
    load_benchmark_catalog,
)
from app.services.benchmark_rewrite import (
    MAX_ORIGINALITY_SOURCE_FINGERPRINTS,
    RewriteValidationError,
    compute_normalized_12gram_sha256s,
    validate_normalized_12gram_sha256s,
)


_SCHEMA = "wx-channel-sanitized-benchmark-import-v1"
_SOURCE_LABEL = "本地 wx_channel 导出（已脱敏）"
_RIGHTS_NOTE = "仅限非公开的结构分析；不得发布、复用或分发参考文件内容。"
_SUPPORTED_SUFFIXES = frozenset({".json", ".csv"})
_WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_COMMENT_ID_FIELDS = ("comment_id", "commentId")
_COMMENTER_ID_FIELDS = ("commenter_id", "commenterId")
_SANITIZED_RECORD_FIELDS = frozenset(
    {
        "public_id_sha256",
        "title",
        "duration",
        "public_metric",
        "abstract_topic",
        "source_comparison_text_sha256s",
        "source_label",
        "observed_at",
        "comment_count",
    }
)
_SANITIZED_IMPORT_FIELDS = frozenset(
    {
        "schema",
        "records",
        "reference_sha256",
        "structural_analysis_rights_note",
    }
)


class WxChannelImportError(ValueError):
    """Raised when an export is not a safe, explicit local snapshot."""


@dataclass(frozen=True, slots=True)
class SanitizedBenchmarkRecord:
    public_id_sha256: str
    title: str
    duration: str
    public_metric: int | float
    abstract_topic: str
    source_comparison_text_sha256s: tuple[str, ...]
    source_label: str
    observed_at: str
    comment_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "public_id_sha256": self.public_id_sha256,
            "title": self.title,
            "duration": self.duration,
            "public_metric": self.public_metric,
            "abstract_topic": self.abstract_topic,
            "source_comparison_text_sha256s": list(self.source_comparison_text_sha256s),
            "source_label": self.source_label,
            "observed_at": self.observed_at,
            "comment_count": self.comment_count,
        }


@dataclass(frozen=True, slots=True)
class SanitizedBenchmarkImport:
    records: tuple[SanitizedBenchmarkRecord, ...]
    catalog: BenchmarkCatalog
    reference_sha256: str | None
    structural_analysis_rights_note: str

    def to_dict(self) -> dict[str, object]:
        """Return the sole serializable, allow-listed export projection."""
        return {
            "schema": _SCHEMA,
            "records": [record.to_dict() for record in self.records],
            "reference_sha256": self.reference_sha256,
            "structural_analysis_rights_note": self.structural_analysis_rights_note,
        }

    def to_json(self) -> str:
        return json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )


def import_wx_channel_export(path: Path) -> SanitizedBenchmarkImport:
    """Parse one local JSON/CSV export without launching or contacting wx_channel."""
    export_path = _validate_export_path(path)
    raw_records = _read_records(export_path)
    reference_sha256 = _load_single_reference_hash(export_path.parent, raw_records)
    records = _sanitize_records(raw_records)
    _reject_live_endpoints(raw_records)
    catalog = _validate_catalog_candidates(records)
    return validate_sanitized_benchmark_import(
        SanitizedBenchmarkImport(
            records=records,
            catalog=catalog,
            reference_sha256=reference_sha256,
            structural_analysis_rights_note=_RIGHTS_NOTE,
        )
    )


def validate_sanitized_benchmark_import(
    value: SanitizedBenchmarkImport,
) -> SanitizedBenchmarkImport:
    """Validate the exact in-memory/serialized wx exchange schema."""
    if (
        type(value) is not SanitizedBenchmarkImport
        or type(value.catalog) is not BenchmarkCatalog
        or type(value.records) is not tuple
        or type(value.catalog.topics) is not tuple
        or any(type(record) is not SanitizedBenchmarkRecord for record in value.records)
        or any(type(topic) is not BenchmarkTopic for topic in value.catalog.topics)
    ):
        raise WxChannelImportError("sanitized import schema")
    for record in value.records:
        try:
            validate_normalized_12gram_sha256s(
                record.source_comparison_text_sha256s,
                require_tuple=True,
            )
        except RewriteValidationError:
            raise WxChannelImportError("sanitized record schema") from None
    payload = value.to_dict()
    if (
        not isinstance(payload, dict)
        or set(payload) != _SANITIZED_IMPORT_FIELDS
        or payload.get("schema") != _SCHEMA
        or value.catalog.schema != "benchmark-topic-catalog-v1"
        or value.structural_analysis_rights_note != _RIGHTS_NOTE
        or (
            value.reference_sha256 is not None
            and (
                not isinstance(value.reference_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", value.reference_sha256) is None
            )
        )
        or len(value.records) != len(value.catalog.topics)
    ):
        raise WxChannelImportError("sanitized import schema")
    for record, topic, serialized in zip(
        value.records,
        value.catalog.topics,
        payload["records"],
        strict=True,
    ):
        if (
            type(topic) is not BenchmarkTopic
            or not isinstance(serialized, dict)
            or set(serialized) != _SANITIZED_RECORD_FIELDS
            or not isinstance(record.public_id_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", record.public_id_sha256) is None
            or record.abstract_topic != f"wx-topic-{record.public_id_sha256[:12]}"
            or isinstance(record.comment_count, bool)
            or not isinstance(record.comment_count, int)
            or record.comment_count < 0
            or topic.title != record.title
            or topic.duration != record.duration
            or topic.public_metric != record.public_metric
            or topic.abstract_topic != record.abstract_topic
            or topic.source_label != record.source_label
            or topic.observed_at != _parse_observed_at(record.observed_at)
        ):
            raise WxChannelImportError("sanitized record schema")
    return value


def _parse_observed_at(value: object) -> datetime:
    if not isinstance(value, str):
        raise WxChannelImportError("sanitized record schema")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise WxChannelImportError("sanitized record schema") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WxChannelImportError("sanitized record schema")
    return parsed


def _validate_export_path(path: Path) -> Path:
    if not isinstance(path, Path) or any(part == ".." for part in path.parts):
        raise WxChannelImportError("path must be an explicit local export")
    if _is_unc_network_path(path):
        raise WxChannelImportError("network path is not allowed")
    if _has_windows_special_path_syntax(path):
        raise WxChannelImportError("Windows path syntax is not allowed")
    if path.suffix.lower() not in _SUPPORTED_SUFFIXES:
        raise WxChannelImportError("path must be a JSON or CSV export")
    if _has_unsafe_link_component(path):
        raise WxChannelImportError("symlink or reparse path is not allowed")
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        raise WxChannelImportError("path cannot be read") from None
    if not resolved.is_file():
        raise WxChannelImportError("path must identify a file")
    return resolved


def _has_windows_special_path_syntax(path: Path) -> bool:
    raw_path = str(path).replace("\\", "/")
    if raw_path.startswith("//./") or raw_path.startswith("//?/"):
        return True
    for part in path.parts:
        trimmed = part.rstrip("\\/")
        if not trimmed or trimmed == path.drive:
            continue
        if (
            ":" in trimmed
            or trimmed.split(".", 1)[0].casefold() in _WINDOWS_RESERVED_NAMES
        ):
            return True
    return False


def _is_unc_network_path(path: Path) -> bool:
    raw_path = str(path).replace("\\", "/")
    return raw_path.startswith("//") and not raw_path.startswith(("//./", "//?/"))


def _has_unsafe_link_component(path: Path) -> bool:
    candidate = path if path.is_absolute() else Path.cwd() / path
    while True:
        if candidate.is_symlink() or _is_reparse_point(candidate):
            return True
        parent = candidate.parent
        if parent == candidate:
            return False
        candidate = parent


def _is_reparse_point(path: Path) -> bool:
    try:
        attributes = getattr(
            path.stat(follow_symlinks=False), "st_file_attributes", None
        )
    except OSError:
        return True
    return attributes is not None and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _read_records(path: Path) -> list[Mapping[str, Any]]:
    try:
        if path.suffix.lower() == ".json":
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                if set(payload) != {"records"}:
                    raise WxChannelImportError("JSON export schema")
                payload = payload["records"]
            if not isinstance(payload, list) or not all(
                isinstance(item, dict) for item in payload
            ):
                raise WxChannelImportError("JSON export records")
            records = payload
        else:
            with path.open("r", encoding="utf-8", newline="") as handle:
                records = list(csv.DictReader(handle))
    except (OSError, UnicodeError, json.JSONDecodeError, csv.Error):
        raise WxChannelImportError("local export") from None
    return records


def _reject_live_endpoints(values: Any) -> None:
    for value in _walk_values(values):
        if not isinstance(value, str):
            continue
        parsed = urlparse(_safety_shadow(value).strip())
        if parsed.scheme in {"http", "https"}:
            raise WxChannelImportError("live endpoint or Hub URL is not an export")


def _walk_values(value: Any) -> Iterable[Any]:
    if isinstance(value, Mapping):
        for nested in value.values():
            yield from _walk_values(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _walk_values(nested)
    else:
        yield value


def _safety_shadow(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character) not in {"Cc", "Cf"}
    )


def _load_single_reference_hash(
    export_parent: Path, records: list[Mapping[str, Any]]
) -> str | None:
    names = {
        value.strip()
        for record in records
        for key in ("reference_file", "referenceFile")
        for value in [record.get(key)]
        if isinstance(value, str) and value.strip()
    }
    if not names:
        return None
    if len(names) != 1:
        raise WxChannelImportError("reference file")
    name = names.pop()
    candidate = Path(name)
    if (
        candidate.is_absolute()
        or any(part == ".." for part in candidate.parts)
        or _has_windows_special_path_syntax(candidate)
    ):
        raise WxChannelImportError("reference path")
    try:
        unresolved_reference = export_parent / candidate
        if _has_unsafe_link_component(unresolved_reference):
            raise WxChannelImportError(
                "reference symlink or reparse path is not allowed"
            )
        reference = unresolved_reference.resolve(strict=True)
        reference.relative_to(export_parent.resolve(strict=True))
        if not reference.is_file():
            raise OSError("not a file")
        return _sha256_file(reference)
    except WxChannelImportError:
        raise
    except (OSError, ValueError):
        raise WxChannelImportError("reference path") from None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _sanitize_records(
    raw_records: list[Mapping[str, Any]],
) -> tuple[SanitizedBenchmarkRecord, ...]:
    grouped: dict[str, SanitizedBenchmarkRecord] = {}
    fingerprints: dict[str, tuple[str, ...]] = {}
    snapshot_comment_counts: dict[str, int] = {}
    comment_row_keys: dict[str, set[str]] = {}
    for raw_record in raw_records:
        record = _sanitize_record(raw_record)
        public_id = record.public_id_sha256
        fingerprint = _source_fingerprint(raw_record, record)
        if public_id in fingerprints and fingerprints[public_id] != fingerprint:
            raise WxChannelImportError("conflicting duplicate source snapshot")
        fingerprints[public_id] = fingerprint
        grouped[public_id] = _merge_snapshot(grouped.get(public_id), record)
        aggregate_count = _snapshot_comment_count(raw_record)
        if aggregate_count is not None:
            snapshot_comment_counts[public_id] = max(
                snapshot_comment_counts.get(public_id, 0), aggregate_count
            )
        comment_row_keys.setdefault(public_id, set()).update(
            _comment_row_keys(raw_record)
        )
    return tuple(
        SanitizedBenchmarkRecord(
            public_id_sha256=record.public_id_sha256,
            title=record.title,
            duration=record.duration,
            public_metric=record.public_metric,
            abstract_topic=record.abstract_topic,
            source_comparison_text_sha256s=(record.source_comparison_text_sha256s),
            source_label=record.source_label,
            observed_at=record.observed_at,
            comment_count=max(
                snapshot_comment_counts.get(public_id, 0),
                len(comment_row_keys[public_id]),
            ),
        )
        for public_id, record in grouped.items()
    )


def _sanitize_record(raw: Mapping[str, Any]) -> SanitizedBenchmarkRecord:
    source_id = _first_text(raw, "video_id", "videoId", "id", "content_id")
    if source_id is None:
        raise WxChannelImportError("record identifier")
    title = _retained_text(raw, "title")
    duration = _retained_text(raw, "duration")
    observed_at = _retained_text(raw, "observed_at", "observedAt")
    metric = _first_value(raw, "public_metric", "like_count", "likeCount", "likes")
    if None in (title, duration, observed_at) or metric is None:
        raise WxChannelImportError("record public metadata")
    public_id_sha256 = hashlib.sha256(
        f"wx-channel-public-id-v1:{source_id}".encode("utf-8")
    ).hexdigest()
    return SanitizedBenchmarkRecord(
        public_id_sha256=public_id_sha256,
        title=title,
        duration=duration,
        public_metric=_number(metric, "public metric"),
        abstract_topic=f"wx-topic-{public_id_sha256[:12]}",
        source_comparison_text_sha256s=_source_comparison_text_sha256s(raw),
        source_label=_SOURCE_LABEL,
        observed_at=observed_at,
        comment_count=0,
    )


def _first_text(raw: Mapping[str, Any], *keys: str) -> str | None:
    value = _first_value(raw, *keys)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _source_comparison_text_sha256s(raw: Mapping[str, Any]) -> tuple[str, ...]:
    fingerprints: set[str] = set()
    for key in ("abstract_topic", "description", "desc"):
        raw_value = raw.get(key)
        if raw_value is None:
            continue
        if not isinstance(raw_value, str):
            raise WxChannelImportError("source comparison text schema")
        value = _retained_text(raw, key)
        if value is None:
            continue
        try:
            fingerprints.update(compute_normalized_12gram_sha256s(value))
        except RewriteValidationError:
            raise WxChannelImportError("source comparison text length") from None
        if len(fingerprints) > MAX_ORIGINALITY_SOURCE_FINGERPRINTS:
            raise WxChannelImportError("source comparison fingerprint length")
    return tuple(sorted(fingerprints))


def _retained_text(raw: Mapping[str, Any], *keys: str) -> str | None:
    value = _first_text(raw, *keys)
    if value is not None and (value.lstrip().startswith(("=", "+", "-", "@"))):
        raise WxChannelImportError("formula-leading retained CSV cell")
    if value is not None and contains_media_location(value):
        raise WxChannelImportError("unsafe retained text")
    return value


def _first_value(raw: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _number(value: Any, label: str) -> int | float:
    if isinstance(value, bool):
        raise WxChannelImportError(label)
    if isinstance(value, str):
        if value.lstrip().startswith(("=", "+", "-", "@")):
            raise WxChannelImportError("formula-leading retained CSV cell")
        try:
            value = float(value) if "." in value else int(value)
        except ValueError:
            raise WxChannelImportError(label) from None
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise WxChannelImportError(label)
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _source_fingerprint(
    raw: Mapping[str, Any], record: SanitizedBenchmarkRecord
) -> tuple[str, ...]:
    author = (
        _first_text(raw, "author", "author_name", "authorName", "author_id", "authorId")
        or ""
    )
    return (
        record.title,
        author,
        record.duration,
        json.dumps(
            [
                _first_text(raw, key)
                for key in ("abstract_topic", "description", "desc")
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )


def _merge_snapshot(
    existing: SanitizedBenchmarkRecord | None, incoming: SanitizedBenchmarkRecord
) -> SanitizedBenchmarkRecord:
    if existing is None:
        return incoming
    latest = max((existing, incoming), key=_snapshot_order_key)
    return SanitizedBenchmarkRecord(
        public_id_sha256=latest.public_id_sha256,
        title=latest.title,
        duration=latest.duration,
        public_metric=max(existing.public_metric, incoming.public_metric),
        abstract_topic=latest.abstract_topic,
        source_comparison_text_sha256s=latest.source_comparison_text_sha256s,
        source_label=latest.source_label,
        observed_at=latest.observed_at,
        comment_count=0,
    )


def _snapshot_order_key(record: SanitizedBenchmarkRecord) -> tuple[datetime, str]:
    try:
        observed = datetime.fromisoformat(record.observed_at.replace("Z", "+00:00"))
    except ValueError:
        raise WxChannelImportError("observed_at") from None
    if observed.tzinfo is None or observed.utcoffset() is None:
        raise WxChannelImportError("observed_at")
    return observed, record.observed_at


def _snapshot_comment_count(raw: Mapping[str, Any]) -> int | None:
    value = _first_value(raw, "comment_count", "commentCount")
    if value is not None:
        parsed = _number(value, "comment count")
        if isinstance(parsed, float) and not parsed.is_integer():
            raise WxChannelImportError("comment count")
        return int(parsed)
    return None


def _comment_row_keys(raw: Mapping[str, Any]) -> set[str]:
    comments = raw.get("comments")
    if isinstance(comments, list):
        return {_comment_identity_key(comment) for comment in comments}
    comment_id = _first_text(raw, *_COMMENT_ID_FIELDS)
    commenter_id = _first_text(raw, *_COMMENTER_ID_FIELDS)
    if comment_id is None and commenter_id is None:
        return set()
    return {_comment_identity_key(_top_level_comment_material(raw, commenter_id or ""))}


def _comment_identity_key(comment: Any) -> str:
    if isinstance(comment, Mapping):
        comment_id = _first_text(comment, *_COMMENT_ID_FIELDS)
        if comment_id is not None:
            return _transient_comment_key({"comment_id": comment_id})
    return _transient_comment_key(comment)


def _top_level_comment_material(
    raw: Mapping[str, Any], commenter_id: str
) -> dict[str, Any]:
    material: dict[str, Any] = {"commenter_id": commenter_id}
    comment_id = _first_text(raw, *_COMMENT_ID_FIELDS)
    if comment_id is not None:
        material["comment_id"] = comment_id
        return material
    for key, value in raw.items():
        normalized_key = key.casefold()
        if (
            normalized_key
            in {"text", "content", "created_at", "createdat", "timestamp"}
            or "comment" in normalized_key
        ) and normalized_key not in {
            "comments",
            "comment_count",
            "commentcount",
            "commenter_id",
            "commenterid",
        }:
            material[key] = value
    return material


def _transient_comment_key(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_catalog_candidates(
    records: tuple[SanitizedBenchmarkRecord, ...],
) -> BenchmarkCatalog:
    payload = {
        "schema": "benchmark-topic-catalog-v1",
        "topics": [
            {
                "title": record.title,
                "duration": record.duration,
                "public_metric": record.public_metric,
                "abstract_topic": record.abstract_topic,
                "source_label": record.source_label,
                "observed_at": record.observed_at,
            }
            for record in records
        ],
    }
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".json", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False)
        try:
            return load_benchmark_catalog(temporary_path)
        finally:
            temporary_path.unlink(missing_ok=True)
    except (OSError, CatalogValidationError):
        raise WxChannelImportError("catalog validation") from None
