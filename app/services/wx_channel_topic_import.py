"""Read-only, privacy-aware importer for local ``nobiyou/wx_channel`` exports.

The upstream application can export link lists (TXT) and richer JSON/CSV
records.  This adapter never starts that application, connects to its Hub, or
uses download/decryption material.  It only reads an explicitly supplied local
file and projects the public topic metadata needed by the catalog workflow.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit, urlunsplit


_SCHEMA = "wx-channel-topic-import-v1"
_SUPPORTED_SUFFIXES = frozenset({".json", ".csv", ".txt"})
_ROW_KEYS = frozenset(
    {
        "id",
        "video_id",
        "videoid",
        "title",
        "desc",
        "description",
        "url",
        "link",
        "author",
        "authorname",
        "author_name",
    }
)
_ENGAGEMENT_KEYS = frozenset(
    {
        "likecount",
        "likes",
        "likenum",
        "commentcount",
        "comments",
        "commentnum",
        "favoritecount",
        "collectcount",
        "favorites",
        "sharecount",
        "shares",
        "forwardcount",
        "viewcount",
        "playcount",
        "views",
    }
)
_TIME_KEYS = frozenset({"createdat", "publishtime", "timestamp", "time"})
_CONTENT_KEYS = frozenset(
    {
        "videoid",
        "title",
        "desc",
        "description",
        "url",
        "link",
        "author",
        "authorname",
    }
)
_EXPLICIT_VIDEO_COLLECTION_KEYS = frozenset({"videos"})
_MAX_JSON_NESTING = 64


class WxChannelTopicImportError(ValueError):
    """Raised when the requested export itself cannot be read safely."""


@dataclass(frozen=True, slots=True)
class ImportIssue:
    row_number: int
    code: str

    def to_dict(self) -> dict[str, object]:
        return {"row_number": self.row_number, "code": self.code}


@dataclass(frozen=True, slots=True)
class WxChannelTopicRecord:
    """Normalized public metadata from one or more duplicate export rows."""

    title: str | None
    author: str | None
    published_at: str | None
    engagement: tuple[tuple[str, int | float], ...]
    original_url: str | None
    source_file: str
    source_evidence: tuple[tuple[str, object], ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "author": self.author,
            "published_at": self.published_at,
            "engagement": dict(self.engagement),
            "original_url": self.original_url,
            "source_file": self.source_file,
            "source_evidence": dict(self.source_evidence),
        }


@dataclass(frozen=True, slots=True)
class WxChannelTopicImport:
    schema: str
    records: tuple[WxChannelTopicRecord, ...]
    issues: tuple[ImportIssue, ...]
    source_file: str
    source_sha256: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "records": [record.to_dict() for record in self.records],
            "issues": [issue.to_dict() for issue in self.issues],
            "source_file": self.source_file,
            "source_sha256": self.source_sha256,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2)


def import_wx_channel_topic_export(path: str | Path) -> WxChannelTopicImport:
    """Import JSON, CSV, or TXT without acting on links or private fields.

    A row without usable public metadata is skipped and reported.  Other valid
    rows continue to be imported, so one malformed JSON object or CSV row never
    invalidates the batch.
    """
    source = _validate_export_path(Path(path))
    raw_rows, read_issues = _read_rows(source)
    try:
        source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    except OSError:
        raise WxChannelTopicImportError("export cannot be read") from None
    records: dict[tuple[str, ...], _MutableRecord] = {}
    issues = list(read_issues)
    for row_number, raw in raw_rows:
        try:
            record, identifier = _normalize_row(raw, source.name, source.suffix[1:])
        except _RowError as error:
            issues.append(ImportIssue(row_number, error.code))
            continue
        record.row_numbers.append(row_number)
        key = _dedupe_key(record, identifier, row_number)
        existing = records.get(key)
        records[key] = record if existing is None else existing.merge(record)
    return WxChannelTopicImport(
        schema=_SCHEMA,
        records=tuple(record.freeze(source_sha256) for record in records.values()),
        issues=tuple(issues),
        source_file=source.name,
        source_sha256=source_sha256,
    )


def _validate_export_path(path: Path) -> Path:
    if path.suffix.lower() not in _SUPPORTED_SUFFIXES:
        raise WxChannelTopicImportError("export must use JSON, CSV, or TXT")
    if _has_symlink_component(path):
        raise WxChannelTopicImportError("export path must not contain a symlink")
    try:
        source = path.resolve(strict=True)
    except OSError as error:
        raise WxChannelTopicImportError("export cannot be read") from error
    if not source.is_file() or source.is_symlink():
        raise WxChannelTopicImportError("export must be a regular local file")
    return source


def _has_symlink_component(path: Path) -> bool:
    """Inspect the caller-supplied path before resolution erases link evidence."""
    candidate = path if path.is_absolute() else Path.cwd() / path
    while True:
        if candidate.is_symlink():
            return True
        parent = candidate.parent
        if parent == candidate:
            return False
        candidate = parent


def _read_rows(path: Path) -> tuple[list[tuple[int, Any]], tuple[ImportIssue, ...]]:
    try:
        if path.suffix.lower() == ".json":
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            return list(_json_rows(payload)), ()
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                return [
                    (number, row)
                    for number, row in enumerate(csv.DictReader(handle), start=2)
                    if row is not None
                ], ()
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError, json.JSONDecodeError, csv.Error) as error:
        raise WxChannelTopicImportError("export format cannot be read") from error
    rows: list[tuple[int, Mapping[str, Any]]] = []
    issues: list[ImportIssue] = []
    for number, line in enumerate(lines, start=1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if value.startswith(("http://", "https://")):
            rows.append((number, {"url": value}))
        else:
            issues.append(ImportIssue(number, "txt_line_not_url"))
    return rows, tuple(issues)


def _json_rows(payload: Any) -> Iterable[tuple[int, Any]]:
    """Yield record-shaped JSON objects through arbitrary bounded nesting."""
    row_number = 0
    visited: set[int] = set()

    def walk(
        value: Any,
        *,
        is_row_candidate: bool,
        direct_export_entry: bool,
        explicit_video_collection: bool,
        depth: int,
    ) -> Iterable[Any]:
        if depth > _MAX_JSON_NESTING:
            if is_row_candidate:
                yield None
            return
        if isinstance(value, list):
            if id(value) in visited:
                return
            visited.add(id(value))
            for item in value:
                yield from walk(
                    item,
                    is_row_candidate=True,
                    direct_export_entry=direct_export_entry,
                    explicit_video_collection=explicit_video_collection,
                    depth=depth + 1,
                )
            return
        if not isinstance(value, Mapping):
            if is_row_candidate:
                yield value
            return
        if id(value) in visited:
            return
        visited.add(id(value))
        normalized_keys = {_field_name(key) for key in value}
        nested_values = [
            (key, nested)
            for key, nested in value.items()
            if isinstance(nested, (list, Mapping))
        ]
        has_strong_identity = _has_strong_video_identity(value)
        has_safe_collection_identity = (
            explicit_video_collection and _has_safe_weak_video_identity(value)
        )
        can_be_record = (
            direct_export_entry or has_strong_identity or has_safe_collection_identity
        )
        is_content_record = bool(normalized_keys & _CONTENT_KEYS) and (can_be_record)
        is_leaf_metadata_record = (
            not nested_values
            and bool(normalized_keys & (_ROW_KEYS | _ENGAGEMENT_KEYS | _TIME_KEYS))
            and can_be_record
        )
        is_malformed_row = (
            is_row_candidate
            and bool(normalized_keys & (_ROW_KEYS | _ENGAGEMENT_KEYS | _TIME_KEYS))
            and not _has_usable_public_metadata(value)
        )
        emits_row = is_content_record or is_leaf_metadata_record or is_malformed_row
        if emits_row:
            yield value
        if nested_values:
            for key, nested in nested_values:
                child_key = _field_name(key)
                yield from walk(
                    nested,
                    is_row_candidate=is_row_candidate and not is_content_record,
                    direct_export_entry=False,
                    # Only a semantically explicit video collection may admit
                    # a weak direct entry, and that entry still needs multiple
                    # usable public signals. Generic data/result wrappers and
                    # arbitrary descendants require a strong video identity.
                    explicit_video_collection=(
                        child_key in _EXPLICIT_VIDEO_COLLECTION_KEYS
                    ),
                    depth=depth + 1,
                )
        elif is_row_candidate and not emits_row and can_be_record:
            yield value

    for value in walk(
        payload,
        is_row_candidate=False,
        direct_export_entry=True,
        explicit_video_collection=False,
        depth=0,
    ):
        row_number += 1
        yield row_number, value


def _has_strong_video_identity(record: Mapping[str, Any]) -> bool:
    """Recognize an independent video-shaped identity from actual values."""
    if _text(_lookup(record, "video_id", "videoid")) is not None:
        return True
    content = _text(_lookup(record, "title", "desc", "description"))
    if content is None:
        return False
    identifier = _text(_lookup(record, "id"))
    url = _text(_lookup(record, "share_url", "shareurl", "url", "link"))
    return identifier is not None or url is not None


def _has_safe_weak_video_identity(record: Mapping[str, Any]) -> bool:
    """Allow weak entries in ``videos`` only with two complementary signals."""
    signals = (
        _text(_lookup(record, "title", "desc", "description")),
        _author(record),
        _safe_url(_lookup(record, "share_url", "shareurl", "url", "link")),
    )
    return sum(signal is not None for signal in signals) >= 2


def _has_usable_public_metadata(record: Mapping[str, Any]) -> bool:
    """Mirror row acceptance when deciding whether to report a malformed row."""
    try:
        _normalize_row(record, "", "")
    except _RowError:
        return False
    return True


@dataclass(slots=True)
class _MutableRecord:
    title: str | None
    author: str | None
    published_at: str | None
    engagement: dict[str, int | float]
    original_url: str | None
    source_file: str
    export_format: str
    row_numbers: list[int]

    def merge(self, incoming: "_MutableRecord") -> "_MutableRecord":
        self.title = self.title or incoming.title
        self.author = self.author or incoming.author
        self.published_at = self.published_at or incoming.published_at
        self.original_url = self.original_url or incoming.original_url
        for name, value in incoming.engagement.items():
            self.engagement[name] = max(value, self.engagement.get(name, value))
        self.row_numbers.extend(incoming.row_numbers)
        return self

    def freeze(self, source_sha256: str) -> WxChannelTopicRecord:
        evidence: tuple[tuple[str, object], ...] = (
            ("export_format", self.export_format),
            ("row_numbers", tuple(self.row_numbers)),
            ("source_sha256", source_sha256),
        )
        return WxChannelTopicRecord(
            title=self.title,
            author=self.author,
            published_at=self.published_at,
            engagement=tuple(sorted(self.engagement.items())),
            original_url=self.original_url,
            source_file=self.source_file,
            source_evidence=evidence,
        )


class _RowError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code


def _normalize_row(
    raw: Mapping[str, Any], source_file: str, export_format: str
) -> tuple[_MutableRecord, str | None]:
    if not isinstance(raw, Mapping):
        raise _RowError("row_not_object")
    title = _text(_lookup(raw, "title", "desc", "description"))
    author = _author(raw)
    published_at = _published_at(
        _lookup(
            raw,
            "created_at",
            "createdat",
            "publish_time",
            "publishtime",
            "timestamp",
            "time",
        )
    )
    original_url = _safe_url(_lookup(raw, "share_url", "shareurl", "url", "link"))
    identifier = _text(_lookup(raw, "video_id", "videoid", "id"))
    engagement = _engagement(raw)
    if not any((title, author, published_at, original_url, identifier, engagement)):
        raise _RowError("row_has_no_public_metadata")
    return (
        _MutableRecord(
            title=title,
            author=author,
            published_at=published_at,
            engagement=engagement,
            original_url=original_url,
            source_file=source_file,
            export_format=export_format,
            row_numbers=[],
        ),
        identifier,
    )


def _field_name(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _lookup(record: Mapping[str, Any], *names: str) -> Any:
    wanted = {_field_name(name) for name in names}
    for key, value in record.items():
        if _field_name(key) in wanted:
            return value
    return None


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value or None


def _author(raw: Mapping[str, Any]) -> str | None:
    value = _lookup(raw, "author", "author_name", "authorname", "nickname")
    if isinstance(value, Mapping):
        return _text(_lookup(value, "nickname", "name", "author_name", "authorname"))
    return _text(value)


def _published_at(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = _text(value)
    if text is None:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat()
    except ValueError:
        return text


def _engagement(raw: Mapping[str, Any]) -> dict[str, int | float]:
    fields = {
        "likes": ("like_count", "likecount", "likes", "like_num", "likenum"),
        "comments": (
            "comment_count",
            "commentcount",
            "comments",
            "comment_num",
            "commentnum",
        ),
        "favorites": (
            "favorite_count",
            "favoritecount",
            "collect_count",
            "collectcount",
            "favorites",
        ),
        "shares": (
            "share_count",
            "sharecount",
            "shares",
            "forward_count",
            "forwardcount",
        ),
        "views": ("view_count", "viewcount", "play_count", "playcount", "views"),
    }
    result: dict[str, int | float] = {}
    for name, aliases in fields.items():
        value = _number(_lookup(raw, *aliases))
        if value is not None:
            result[name] = value
    return result


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if not value:
            return None
        multiplier = 10_000 if value.casefold().endswith("w") else 1
        if multiplier != 1:
            value = value[:-1]
        try:
            value = float(value) if "." in value else int(value)
        except ValueError:
            return None
        value *= multiplier
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _safe_url(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username or parsed.password or not _is_public_host(parsed.hostname):
        return None
    # wx_channel exports can carry ephemeral signed download credentials under
    # many names.  Keep only the stable public URL path; preserving any query
    # parameter is an unnecessary disclosure risk.
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _is_public_host(hostname: str) -> bool:
    host = hostname.rstrip(".").casefold()
    if (
        not host
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal", ".lan", ".home"))
    ):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = _legacy_ipv4_address(host)
        if address is not None:
            return address.is_global
        # A single-label host is normally a local resolver name.  Do not rely
        # on DNS (or make a network request) to determine whether it is public.
        return "." in host
    return address.is_global


def _legacy_ipv4_address(host: str) -> ipaddress.IPv4Address | None:
    """Recognize obsolete numeric IPv4 spellings before treating them as DNS."""
    pieces = host.split(".")
    if not 1 <= len(pieces) <= 4:
        return None
    values: list[int] = []
    try:
        for piece in pieces:
            if not piece:
                return None
            base = (
                16
                if piece.casefold().startswith("0x")
                else 8
                if piece.startswith("0") and len(piece) > 1
                else 10
            )
            values.append(int(piece, base))
    except ValueError:
        return None
    try:
        if len(values) == 1:
            encoded = values[0]
        elif len(values) == 2 and values[0] <= 0xFF and values[1] <= 0xFFFFFF:
            encoded = (values[0] << 24) | values[1]
        elif (
            len(values) == 3
            and values[0] <= 0xFF
            and values[1] <= 0xFF
            and values[2] <= 0xFFFF
        ):
            encoded = (values[0] << 24) | (values[1] << 16) | values[2]
        elif len(values) == 4 and all(value <= 0xFF for value in values):
            encoded = sum(
                value << (8 * (3 - index)) for index, value in enumerate(values)
            )
        else:
            return None
        return ipaddress.IPv4Address(encoded)
    except ipaddress.AddressValueError:
        return None


def _dedupe_key(
    record: _MutableRecord, identifier: str | None, row_number: int
) -> tuple[str, ...]:
    if identifier:
        return ("id", identifier.casefold())
    if record.original_url:
        return ("url", record.original_url.casefold())
    metadata_key = (
        _normalized(record.title),
        _normalized(record.author),
        record.published_at or "",
    )
    if any(metadata_key):
        return ("metadata", *metadata_key)
    # Engagement alone identifies neither a video nor an account.  Retaining
    # such rows separately prevents accidental data loss during import.
    return ("row", str(row_number))


def _normalized(value: str | None) -> str:
    return "" if value is None else "".join(value.casefold().split())


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, "error: invalid command\n")


def main(argv: list[str] | None = None) -> int:
    parser = _SafeArgumentParser(
        description="Import a local wx_channel JSON, CSV, or TXT export without network access."
    )
    parser.add_argument("export", type=Path, help="local export file")
    parser.add_argument(
        "--output", type=Path, help="write normalized JSON to this file"
    )
    args = parser.parse_args(argv)
    try:
        result = import_wx_channel_topic_export(args.export)
        payload = result.to_json()
    except Exception:
        sys.stderr.write("error: invalid export\n")
        return 2
    if not args.output:
        print(payload)
        return 0
    try:
        args.output.write_text(payload + "\n", encoding="utf-8")
    except (OSError, UnicodeError):
        sys.stderr.write("error: output write failed\n")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
