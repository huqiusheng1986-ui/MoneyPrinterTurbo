from __future__ import annotations

import csv
import hashlib
import json
import logging
from pathlib import Path
import traceback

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
    assert (
        imported.records[0].public_id_sha256
        == hashlib.sha256(b"wx-channel-public-id-v1:wx-video-42").hexdigest()
    )
    assert imported.records[0].comment_count == 1
    assert imported.records[0].source_label == "本地 wx_channel 导出（已脱敏）"
    assert "public_id" not in imported.to_dict()["records"][0]
    assert "public_id_sha256" in imported.to_dict()["records"][0]


def test_import_drops_raw_description_and_retains_only_its_comparison_hash(
    tmp_path: Path,
) -> None:
    """Retaining description/desc text would leak benchmark copy into authoring."""
    raw_description = "晚饭以后沿河缓慢步行十二分钟"
    export = _write_json(
        tmp_path / "description.json",
        [_record(description=raw_description)],
    )

    imported = import_wx_channel_export(export)
    record = imported.records[0]
    serialized = imported.to_json()

    assert raw_description not in serialized
    assert raw_description not in record.abstract_topic
    assert record.source_comparison_text_sha256s == tuple(
        sorted(
            {
                hashlib.sha256(
                    raw_description[index : index + 12].encode("utf-8")
                ).hexdigest()
                for index in range(len(raw_description) - 11)
            }
        )
    )


def test_import_emits_sorted_deduplicated_normalized_12gram_hashes(
    tmp_path: Path,
) -> None:
    """Whole-text hashing or unstable gram ordering would miss substring copies."""
    export = _write_json(
        tmp_path / "ngrams.json",
        [_record(description="abcdefghijklmn")],
    )
    expected = tuple(
        sorted(
            {
                hashlib.sha256(gram.encode("utf-8")).hexdigest()
                for gram in ("abcdefghijkl", "bcdefghijklm", "cdefghijklmn")
            }
        )
    )

    record = import_wx_channel_export(export).records[0]

    assert record.source_comparison_text_sha256s == expected


def test_import_description_shorter_than_12_normalized_codepoints_has_no_grams(
    tmp_path: Path,
) -> None:
    """Padding or whole-text fallback would create misleading 12-gram evidence."""
    export = _write_json(
        tmp_path / "short-description.json",
        [_record(description="short")],
    )

    record = import_wx_channel_export(export).records[0]

    assert record.source_comparison_text_sha256s == ()


@pytest.mark.parametrize("description", ("x" * 5000, ["not", "text"]))
def test_import_rejects_abnormal_or_oversized_description_fingerprinting_input(
    tmp_path: Path,
    description: object,
) -> None:
    """Unbounded or structured descriptions must not drive fingerprint work."""
    export = _write_json(
        tmp_path / "abnormal-description.json",
        [_record(description=description)],
    )

    with pytest.raises(WxChannelImportError, match="comparison|length"):
        import_wx_channel_export(export)


def test_sanitized_record_serializer_has_the_exact_fingerprint_schema(
    tmp_path: Path,
) -> None:
    """Dropping or adding a sanitized record field must fail the exchange contract."""
    imported = import_wx_channel_export(
        _write_json(tmp_path / "schema.json", [_record()])
    )

    assert set(imported.to_dict()["records"][0]) == {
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
    export = _write_json(
        tmp_path / "export.json", [_record(reference_file=reference.name)]
    )

    imported = import_wx_channel_export(export)
    serialized = imported.to_json()

    assert (
        imported.reference_sha256 == hashlib.sha256(reference.read_bytes()).hexdigest()
    )
    assert (
        imported.structural_analysis_rights_note
        == "仅限非公开的结构分析；不得发布、复用或分发参考文件内容。"
    )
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


def test_import_rejects_records_that_fail_the_catalog_safety_gate(
    tmp_path: Path,
) -> None:
    """Catches bypassing Task 1's no-media catalog validation during conversion."""
    export = _write_json(
        tmp_path / "export.json", [_record(title="s3://media.test/video")]
    )

    with pytest.raises(WxChannelImportError, match="unsafe retained text"):
        import_wx_channel_export(export)


@pytest.mark.parametrize(
    ("changes", "secret"),
    (
        (
            {"like_count": "Bearer raw-conversion-secret"},
            "Bearer raw-conversion-secret",
        ),
        (
            {"comments": None, "comment_count": "Bearer raw-comment-secret"},
            "Bearer raw-comment-secret",
        ),
    ),
)
def test_import_conversion_errors_do_not_chain_raw_input_into_tracebacks_or_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    changes: dict[str, object],
    secret: str,
) -> None:
    """Catches a conversion cause leaking a token when an application logs the error."""
    export = _write_json(tmp_path / "malformed.json", [_record(**changes)])

    with pytest.raises(WxChannelImportError) as raised:
        import_wx_channel_export(export)
    rendered_traceback = "".join(traceback.format_exception(raised.value))
    with caplog.at_level(logging.ERROR):
        logging.getLogger("wx-channel-import-test").exception(
            "sanitized import failure", exc_info=raised.value
        )

    assert secret not in rendered_traceback
    assert secret not in caplog.text


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("title", "ｈｔｔｐｓ://media.example.test/clip"),
        ("duration", "ｈｔｔｐｓ://media.example.test/clip"),
        ("description", "h\u200bttps://media.example.test/clip"),
        ("observed_at", "ｈｔｔｐｓ://media.example.test/clip"),
    ),
)
def test_import_rejects_normalized_url_evasion_in_every_retained_text_field(
    tmp_path: Path, field: str, value: str
) -> None:
    """Catches full-width or format-control URL evasion before catalog conversion."""
    export = _write_json(tmp_path / "unicode-url.json", [_record(**{field: value})])

    with pytest.raises(WxChannelImportError, match="unsafe retained text"):
        import_wx_channel_export(export)


def test_import_rejects_formula_leading_retained_csv_cells(tmp_path: Path) -> None:
    """Catches spreadsheet formulas surviving the local CSV import boundary."""
    export = tmp_path / "formula.csv"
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
            ),
        )
        writer.writeheader()
        writer.writerow(
            {
                "video_id": "formula-id",
                "title": ' =HYPERLINK("https://evil.test")',
                "duration": "00:46",
                "like_count": "8",
                "description": "日常观察",
                "observed_at": "2026-08-24T16:00:00+08:00",
            }
        )

    with pytest.raises(WxChannelImportError, match="formula"):
        import_wx_channel_export(export)


def test_import_rejects_conflicting_duplicate_source_snapshots(tmp_path: Path) -> None:
    """Catches one source ID being silently assigned incompatible public metadata."""
    export = _write_json(
        tmp_path / "conflict.json",
        [_record(), _record(title="冲突的标题", author="different-author")],
    )

    with pytest.raises(WxChannelImportError, match="conflicting duplicate"):
        import_wx_channel_export(export)


def test_import_duplicate_snapshot_counts_are_idempotent_but_comment_rows_aggregate(
    tmp_path: Path,
) -> None:
    """Catches duplicate snapshots inflating aggregates while collapsing distinct comment rows."""
    snapshot = _record(comments=None, comment_count=7)
    comment_a = _record(comments=None, commenter_id="comment-a")
    comment_b = _record(comments=None, commenter_id="comment-b")
    export = _write_json(
        tmp_path / "duplicates.json",
        [snapshot, snapshot, comment_a, comment_a, comment_b],
    )

    imported = import_wx_channel_export(export)

    assert len(imported.records) == 1
    assert imported.records[0].comment_count == 7


def test_import_rejects_symlinked_export_and_reference_files(tmp_path: Path) -> None:
    """Catches using symlinks to escape the explicit export directory boundary."""
    export = _write_json(tmp_path / "real.json", [_record()])
    export_link = tmp_path / "export-link.json"
    reference = tmp_path / "real-reference.txt"
    reference.write_text("reference", encoding="utf-8")
    reference_link = tmp_path / "reference-link.txt"
    try:
        export_link.symlink_to(export)
        reference_link.symlink_to(reference)
    except OSError:
        pytest.skip("symlink creation is unavailable in this test environment")
    reference_export = _write_json(
        tmp_path / "reference-export.json",
        [_record(reference_file=reference_link.name)],
    )

    with pytest.raises(WxChannelImportError, match="symlink"):
        import_wx_channel_export(export_link)
    with pytest.raises(WxChannelImportError, match="symlink"):
        import_wx_channel_export(reference_export)


@pytest.mark.parametrize("path", (Path(r"\\.\NUL.json"), Path("export.json:alternate")))
def test_import_rejects_windows_device_and_ads_path_syntax(path: Path) -> None:
    """Catches Windows device names and alternate data streams before filesystem access."""
    with pytest.raises(WxChannelImportError, match="Windows path"):
        import_wx_channel_export(path)


@pytest.mark.parametrize(
    "path", (Path(r"\\server\share\export.json"), Path("//server/share/export.json"))
)
def test_import_rejects_unc_paths_before_any_filesystem_access(
    monkeypatch: pytest.MonkeyPatch, path: Path
) -> None:
    """Catches UNC paths reaching symlink, stat, resolve, or read operations."""
    calls: list[str] = []

    path_type = type(path)
    for method in ("is_symlink", "is_file", "resolve", "stat"):
        original = getattr(path_type, method)

        def guard(
            self: Path,
            *args: object,
            _original: object = original,
            **kwargs: object,
        ) -> object:
            if self == path:
                calls.append(method)
                raise AssertionError("UNC rejection must precede filesystem access")
            return _original(self, *args, **kwargs)  # type: ignore[operator]

        monkeypatch.setattr(path_type, method, guard)

    with pytest.raises(WxChannelImportError, match="network path"):
        import_wx_channel_export(path)
    assert calls == []


def test_import_rejects_windows_reparse_point_component_when_attributes_are_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Catches a junction/reparse point even when it is not reported as a symlink."""
    export = _write_json(tmp_path / "reparse.json", [_record()])

    class ReparseStat:
        st_file_attributes = 0x0400
        st_mode = 0o100644

    original_stat = type(export).stat

    def controlled_stat(self: Path, *args: object, **kwargs: object) -> object:
        if self == export:
            return ReparseStat()
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(type(export), "is_symlink", lambda self: False)
    monkeypatch.setattr(type(export), "stat", controlled_stat)

    with pytest.raises(WxChannelImportError, match="reparse"):
        import_wx_channel_export(export)


def test_import_rejects_duplicate_source_with_conflicting_abstract_topic(
    tmp_path: Path,
) -> None:
    """Catches duplicate IDs whose retained abstract topic differs despite matching titles."""
    export = _write_json(
        tmp_path / "abstract-conflict.json",
        [_record(), _record(description="不同的日常观察摘要")],
    )

    with pytest.raises(WxChannelImportError, match="conflicting duplicate"):
        import_wx_channel_export(export)


def test_import_repeated_snapshots_choose_latest_metadata_independent_of_row_order(
    tmp_path: Path,
) -> None:
    """Catches row order deciding the retained observation or public metric."""
    earlier = _record(
        observed_at="2026-08-24T08:00:00+08:00",
        like_count=11,
        comments=None,
        comment_count=7,
    )
    later = _record(
        observed_at="2026-08-24T18:00:00+08:00",
        like_count=4,
        comments=None,
        comment_count=3,
    )
    first = import_wx_channel_export(
        _write_json(tmp_path / "first.json", [earlier, later])
    )
    second = import_wx_channel_export(
        _write_json(tmp_path / "second.json", [later, earlier])
    )

    assert first.to_dict() == second.to_dict()
    assert first.records[0].observed_at == "2026-08-24T18:00:00+08:00"
    assert first.records[0].public_metric == 11
    assert first.records[0].comment_count == 7


def test_import_distinguishes_comment_content_for_one_commenter_without_retaining_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Catches collapsing distinct same-commenter comments or serializing their raw fields."""
    first_comment = _record(
        comments=None,
        commenter_id="raw-commenter",
        comment_text="first raw comment",
        comment_at="2026-08-24T08:00:00+08:00",
    )
    second_comment = _record(
        comments=None,
        commenter_id="raw-commenter",
        comment_text="second raw comment",
        comment_at="2026-08-24T08:01:00+08:00",
    )
    export = _write_json(
        tmp_path / "comments.json", [first_comment, first_comment, second_comment]
    )

    with caplog.at_level(logging.DEBUG):
        imported = import_wx_channel_export(export)

    observable_output = imported.to_json() + "\n" + caplog.text
    assert imported.records[0].comment_count == 2
    for raw_value in ("raw-commenter", "first raw comment", "second raw comment"):
        assert raw_value not in observable_output


def test_import_uses_comment_id_to_deduplicate_changed_comment_snapshots(
    tmp_path: Path,
) -> None:
    """Catches treating revised copies of one comment ID as separate comments."""
    initial = _record(
        comments=None,
        commenter_id="commenter",
        comment_id="comment-7",
        comment_text="same",
    )
    revised = _record(
        comments=None,
        commenter_id="commenter",
        comment_id="comment-7",
        comment_text="new",
    )
    distinct = _record(
        comments=None,
        commenter_id="commenter",
        comment_id="comment-8",
        comment_text="same",
    )

    imported = import_wx_channel_export(
        _write_json(tmp_path / "comment-id.json", [initial, revised, distinct])
    )

    assert imported.records[0].comment_count == 2


def test_import_rejects_raw_different_canonically_equivalent_duplicate_metadata_in_any_order(
    tmp_path: Path,
) -> None:
    """Catches choosing a row-order-dependent visible spelling for one source snapshot."""
    first = _record(title="Ａ", description="Ｂ", author="Ｃ")
    second = _record(title="A", description="B", author="C")

    for filename, records in (
        ("canonical-first.json", [first, second]),
        ("raw-first.json", [second, first]),
    ):
        with pytest.raises(WxChannelImportError, match="conflicting duplicate"):
            import_wx_channel_export(_write_json(tmp_path / filename, records))


def test_import_normalizes_equal_numeric_metrics_for_equal_timestamp_snapshots_in_any_order(
    tmp_path: Path,
) -> None:
    """Catches 1 versus 1.0 or equal timestamps making serialized output depend on row order."""
    integer_metric = _record(like_count=1, comments=None)
    float_metric = _record(like_count=1.0, comments=None)

    first = import_wx_channel_export(
        _write_json(tmp_path / "integer-first.json", [integer_metric, float_metric])
    )
    second = import_wx_channel_export(
        _write_json(tmp_path / "float-first.json", [float_metric, integer_metric])
    )

    assert first.to_json() == second.to_json()
    assert first.records[0].public_metric == 1
    assert type(first.records[0].public_metric) is int


@pytest.mark.parametrize("metric", (True, float("nan"), float("inf")))
def test_import_rejects_boolean_and_nonfinite_public_metrics(
    tmp_path: Path, metric: object
) -> None:
    """Catches non-numeric JSON values becoming a deterministic public performance metric."""
    export = _write_json(tmp_path / "bad-metric.json", [_record(like_count=metric)])

    with pytest.raises(WxChannelImportError, match="public metric"):
        import_wx_channel_export(export)
