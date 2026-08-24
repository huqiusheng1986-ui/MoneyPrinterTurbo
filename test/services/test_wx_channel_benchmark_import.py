from __future__ import annotations

import csv
import hashlib
import json
import logging
from pathlib import Path

import pytest

from app.services.wx_channel_benchmark_import import (
    WxChannelImportError,
    import_wx_channel_export,
)


def _record(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "video_id": "wx-video-42",
        "title": "晚餐后散步的日常记录",
        "duration": "00:46",
        "like_count": 128,
        "description": "记录饭后轻松活动的主观感受",
        "observed_at": "2026-08-24T16:00:00+08:00",
        "comments": [{"commenter_id": "commenter-1", "text": "已看"}],
    }
    record.update(changes)
    return record


def _write_json(path: Path, records: list[dict[str, object]]) -> Path:
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return path


def test_import_json_sanitizes_public_metadata_and_converts_through_catalog(
    tmp_path: Path,
) -> None:
    """Catches retaining a source identifier or skipping Task 1 catalog validation."""
    export = _write_json(tmp_path / "export.json", [_record()])

    imported = import_wx_channel_export(export)

    assert imported.catalog.topics[0].title == "晚餐后散步的日常记录"
    assert imported.catalog.topics[0].public_metric == 128
    assert imported.records[0].public_id == hashlib.sha256(
        b"wx-channel-public-id-v1:wx-video-42"
    ).hexdigest()
    assert imported.records[0].comment_count == 1
    assert imported.records[0].source_label == "本地 wx_channel 导出（已脱敏）"


def test_import_csv_aggregates_comment_counts_and_removes_duplicate_public_ids(
    tmp_path: Path,
) -> None:
    """Catches duplicate exports or comment rows inflating the sanitized record set."""
    export = tmp_path / "export.csv"
    with export.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "video_id",
                "title",
                "duration",
                "like_count",
                "description",
                "observed_at",
                "commenter_id",
            ),
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "video_id": "wx-video-9",
                    "title": "早餐前后的精神状态记录",
                    "duration": "00:35",
                    "like_count": "9",
                    "description": "用日常感受观察作息变化",
                    "observed_at": "2026-08-24T09:00:00+08:00",
                    "commenter_id": "raw-commenter-a",
                },
                {
                    "video_id": "wx-video-9",
                    "title": "早餐前后的精神状态记录",
                    "duration": "00:35",
                    "like_count": "9",
                    "description": "用日常感受观察作息变化",
                    "observed_at": "2026-08-24T09:00:00+08:00",
                    "commenter_id": "raw-commenter-b",
                },
            ]
        )

    imported = import_wx_channel_export(export)

    assert len(imported.records) == 1
    assert imported.records[0].comment_count == 2
    assert len(imported.catalog.topics) == 1


def test_import_retains_only_reference_hash_and_nonpublishable_rights_note(
    tmp_path: Path,
) -> None:
    """Catches retaining user reference content or a path instead of its allowed digest."""
    reference = tmp_path / "reference.txt"
    reference.write_text("reference media bytes must not be retained", encoding="utf-8")
    export = _write_json(tmp_path / "export.json", [_record(reference_file=reference.name)])

    imported = import_wx_channel_export(export)
    serialized = imported.to_json()

    assert imported.reference_sha256 == hashlib.sha256(reference.read_bytes()).hexdigest()
    assert imported.structural_analysis_rights_note == "仅限非公开的结构分析；不得发布、复用或分发参考文件内容。"
    assert reference.name not in serialized
    assert "reference media bytes" not in serialized


def test_import_drops_sensitive_source_fields_from_serialized_output_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Catches secrets, media, account bindings, or raw commenter IDs escaping the boundary."""
    secret_values = {
        "url": "signed-media-url",
        "key": "super-secret-key",
        "decryptorPrefix": "decrypt-prefix",
        "cookies": "session=private",
        "authorization": "Bearer private-token",
        "device_id": "bound-device",
        "account_binding": "bound-account",
        "comments": [{"commenter_id": "raw-commenter-id", "text": "comment text"}],
    }
    export = _write_json(tmp_path / "export.json", [_record(**secret_values)])

    with caplog.at_level(logging.DEBUG):
        imported = import_wx_channel_export(export)

    observable_output = imported.to_json() + "\n" + caplog.text
    for value in (
        "signed-media-url",
        "super-secret-key",
        "decrypt-prefix",
        "session=private",
        "Bearer private-token",
        "bound-device",
        "bound-account",
        "raw-commenter-id",
        "comment text",
    ):
        assert value not in observable_output
    assert imported.records[0].comment_count == 1


@pytest.mark.parametrize(
    ("filename", "records", "message"),
    (
        ("../escaped.json", [_record()], "path"),
        ("hub.json", [_record(url="http://127.0.0.1:8080/hub")], "endpoint"),
        ("remote.json", [_record(url="https://api.example.test/export")], "endpoint"),
    ),
)
def test_import_rejects_path_escapes_and_live_endpoints(
    tmp_path: Path, filename: str, records: list[dict[str, object]], message: str
) -> None:
    """Catches reading outside an explicit export or treating a live Hub as an export."""
    if filename.startswith("../"):
        escaped = tmp_path.parent / "escaped.json"
        _write_json(escaped, records)
        path = tmp_path / filename
    else:
        path = _write_json(tmp_path / filename, records)

    with pytest.raises(WxChannelImportError, match=message):
        import_wx_channel_export(path)


def test_import_rejects_records_that_fail_the_catalog_safety_gate(tmp_path: Path) -> None:
    """Catches bypassing Task 1's no-media catalog validation during conversion."""
    export = _write_json(tmp_path / "export.json", [_record(title="s3://media.test/video")])

    with pytest.raises(WxChannelImportError, match="catalog"):
        import_wx_channel_export(export)
