from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.services.wx_channel_topic_import import (
    WxChannelTopicImportError,
    import_wx_channel_topic_export,
)


FIXTURES = Path(__file__).parents[1] / "fixtures" / "wx_channel"


def test_import_json_normalizes_nested_export_deduplicates_and_reports_bad_rows() -> None:
    result = import_wx_channel_topic_export(FIXTURES / "mixed-export.json")

    assert len(result.records) == 1
    record = result.records[0]
    assert record.title == "晚饭后散步的三个观察"
    assert record.author == "生活观察员"
    assert record.published_at == "2024-08-24T05:20:00+00:00"
    assert dict(record.engagement) == {"comments": 38, "likes": 12300}
    assert record.original_url == "https://channels.weixin.qq.com/pages/example?scene=1"
    assert record.source_file == "mixed-export.json"
    assert dict(record.source_evidence)["row_numbers"] == (1, 2)
    assert {issue.code for issue in result.issues} == {
        "row_not_object",
        "row_has_no_public_metadata",
    }


def test_import_csv_keeps_available_fields_and_never_serializes_sensitive_input() -> None:
    result = import_wx_channel_topic_export(FIXTURES / "records.csv")

    assert len(result.records) == 2
    first = result.records[0]
    assert first.title == "起床后先喝水还是先吃饭"
    assert first.author == "健康笔记"
    assert first.published_at == "2026-08-24T09:30:00"
    assert dict(first.engagement) == {"comments": 1, "likes": 2}
    assert first.original_url == "https://channels.weixin.qq.com/pages/csv?scene=2"
    serialized = result.to_json()
    assert "private-cookie" not in serialized
    assert "hidden" not in serialized
    assert "another-secret" not in serialized


def test_import_txt_accepts_link_only_rows_and_reports_non_links() -> None:
    result = import_wx_channel_topic_export(FIXTURES / "links.txt")

    assert [record.original_url for record in result.records] == [
        "https://channels.weixin.qq.com/pages/first",
        "https://channels.weixin.qq.com/pages/second",
    ]
    assert [(issue.row_number, issue.code) for issue in result.issues] == [
        (3, "txt_line_not_url")
    ]


def test_import_continues_after_malformed_mapping_and_deduplicates_by_safe_url(
    tmp_path: Path,
) -> None:
    export = tmp_path / "wrapped.json"
    export.write_text(
        json.dumps(
            {
                "items": [
                    {"title": "first", "url": "https://channels.weixin.qq.com/a"},
                    {"title": "first", "url": "https://channels.weixin.qq.com/a"},
                    {"title": ["bad type"]},
                    {"title": "second", "url": "http://127.0.0.1/private"},
                ]
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert len(result.records) == 2
    assert dict(result.records[0].source_evidence)["row_numbers"] == (1, 2)
    assert any(issue.code == "row_has_no_public_metadata" for issue in result.issues)
    assert result.records[-1].original_url is None


@pytest.mark.parametrize("suffix", (".md", ".xlsx"))
def test_import_rejects_unsupported_sources(tmp_path: Path, suffix: str) -> None:
    source = tmp_path / f"export{suffix}"
    source.write_text("irrelevant", encoding="utf-8")

    with pytest.raises(WxChannelTopicImportError, match="JSON, CSV, or TXT"):
        import_wx_channel_topic_export(source)


def test_cli_writes_normalized_json_without_disclosing_source_path(tmp_path: Path) -> None:
    output = tmp_path / "normalized.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.wx_channel_topic_import",
            str(FIXTURES / "links.txt"),
            "--output",
            str(output),
        ],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=False,
    )

    assert process.returncode == 0, process.stderr
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["schema"] == "wx-channel-topic-import-v1"
    assert str(FIXTURES.parent) not in output.read_text(encoding="utf-8")
