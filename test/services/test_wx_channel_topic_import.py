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


def test_import_json_normalizes_nested_export_deduplicates_and_reports_bad_rows() -> (
    None
):
    result = import_wx_channel_topic_export(FIXTURES / "mixed-export.json")

    assert len(result.records) == 1
    record = result.records[0]
    assert record.title == "晚饭后散步的三个观察"
    assert record.author == "生活观察员"
    assert record.published_at == "2024-08-24T05:20:00+00:00"
    assert dict(record.engagement) == {"comments": 38, "likes": 12300}
    assert record.original_url == "https://channels.weixin.qq.com/pages/example"
    assert record.source_file == "mixed-export.json"
    assert dict(record.source_evidence)["row_numbers"] == (1, 2)
    assert {issue.code for issue in result.issues} == {"row_not_object"}


def test_import_csv_keeps_available_fields_and_never_serializes_sensitive_input() -> (
    None
):
    result = import_wx_channel_topic_export(FIXTURES / "records.csv")

    assert len(result.records) == 2
    first = result.records[0]
    assert first.title == "起床后先喝水还是先吃饭"
    assert first.author == "健康笔记"
    assert first.published_at == "2026-08-24T09:30:00"
    assert dict(first.engagement) == {"comments": 1, "likes": 2}
    assert first.original_url == "https://channels.weixin.qq.com/pages/csv"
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


def test_cli_writes_normalized_json_without_disclosing_source_path(
    tmp_path: Path,
) -> None:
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


def test_import_removes_all_url_queries_including_signed_credential_variants(
    tmp_path: Path,
) -> None:
    export = tmp_path / "signed.json"
    export.write_text(
        json.dumps(
            [
                {
                    "title": "公开题目",
                    "url": (
                        "https://channels.weixin.qq.com/a?sig=abc&pass_ticket=def"
                        "&ticket=ghi&scene=1"
                    ),
                }
            ]
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert result.records[0].original_url == "https://channels.weixin.qq.com/a"
    serialized = result.to_json()
    for secret in ("abc", "def", "ghi"):
        assert secret not in serialized


@pytest.mark.parametrize(
    "url",
    (
        "http://localhost./private",
        "http://printer.local/private",
        "http://192.168.1.3/private",
        "http://127.0.0.1/private",
        "http://127.1/private",
        "http://2130706433/private",
        "http://0x7f000001/private",
        "http://0177.0.0.1/private",
        "http://[::1]/private",
        "http://[::ffff:127.0.0.1]/private",
        "http://[fe80::1]/private",
    ),
)
def test_import_rejects_non_public_network_urls(tmp_path: Path, url: str) -> None:
    export = tmp_path / "private-url.json"
    export.write_text(json.dumps([{"title": "题目", "url": url}]), encoding="utf-8")

    result = import_wx_channel_topic_export(export)

    assert result.records[0].original_url is None
    assert url not in result.to_json()


def test_import_keeps_distinct_engagement_only_rows(tmp_path: Path) -> None:
    export = tmp_path / "engagement-only.json"
    export.write_text(
        json.dumps([{"like_count": 1}, {"like_count": 2}]), encoding="utf-8"
    )

    result = import_wx_channel_topic_export(export)

    assert [dict(record.engagement) for record in result.records] == [
        {"likes": 1},
        {"likes": 2},
    ]
    assert [
        dict(record.source_evidence)["row_numbers"] for record in result.records
    ] == [
        (1,),
        (2,),
    ]


def test_import_finds_record_in_arbitrarily_named_nested_json_wrapper(
    tmp_path: Path,
) -> None:
    export = tmp_path / "arbitrary-nesting.json"
    export.write_text(
        json.dumps(
            {
                "unrelated_wrapper": {
                    "another_level": [
                        {
                            "result": {
                                "title": "深层题目",
                                "authorName": "公开作者",
                                "url": "https://channels.weixin.qq.com/deep?ticket=secret",
                            }
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert len(result.records) == 1
    assert result.records[0].title == "深层题目"
    assert result.records[0].author == "公开作者"
    assert result.records[0].original_url == "https://channels.weixin.qq.com/deep"


def test_import_descends_past_timestamp_and_engagement_containers_without_duplicates(
    tmp_path: Path,
) -> None:
    export = tmp_path / "metadata-containers.json"
    export.write_text(
        json.dumps(
            {
                "timestamp": 1724476800,
                "data": {
                    "title": "时间容器内的真实记录",
                    "url": "https://channels.weixin.qq.com/timestamp-record",
                },
                "aggregate": {
                    "like_count": 999,
                    "list": [
                        {
                            "payload": {
                                "title": "互动容器内的真实记录",
                                "url": "https://channels.weixin.qq.com/engagement-record",
                            }
                        }
                    ],
                },
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.original_url) for record in result.records] == [
        ("时间容器内的真实记录", "https://channels.weixin.qq.com/timestamp-record"),
        ("互动容器内的真实记录", "https://channels.weixin.qq.com/engagement-record"),
    ]
    assert all(record.title is not None for record in result.records)


def test_import_does_not_promote_comment_or_detail_children_but_keeps_deep_video_list(
    tmp_path: Path,
) -> None:
    export = tmp_path / "record-children.json"
    export.write_text(
        json.dumps(
            {
                "title": "父主题记录",
                "url": "https://channels.weixin.qq.com/parent",
                "comments": [
                    {"author": "评论作者", "text": "评论内容"},
                    {"detail": {"desc": "评论片段"}},
                ],
                "metadata": {"author": "详情作者", "desc": "详情摘要"},
                "data": {
                    "list": [
                        {
                            "payload": {
                                "title": "深层独立视频",
                                "url": "https://channels.weixin.qq.com/deep-video",
                            }
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.original_url) for record in result.records] == [
        ("父主题记录", "https://channels.weixin.qq.com/parent"),
        ("深层独立视频", "https://channels.weixin.qq.com/deep-video"),
    ]
    serialized = result.to_json()
    for child_text in ("评论作者", "评论内容", "评论片段", "详情作者", "详情摘要"):
        assert child_text not in serialized


def test_import_does_not_promote_comments_below_explicit_data_wrapper(
    tmp_path: Path,
) -> None:
    export = tmp_path / "data-comments.json"
    export.write_text(
        json.dumps(
            {
                "title": "parent",
                "url": "https://channels.weixin.qq.com/p",
                "data": {
                    "comments": [{"author": "leaked commenter", "text": "comment text"}]
                },
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.author) for record in result.records] == [
        ("parent", None)
    ]
    assert "leaked commenter" not in result.to_json()


def test_import_does_not_promote_author_comment_directly_in_data_list(
    tmp_path: Path,
) -> None:
    export = tmp_path / "data-list-comment.json"
    export.write_text(
        json.dumps(
            {
                "title": "parent",
                "url": "https://channels.weixin.qq.com/p",
                "data": [{"author": "commenter", "text": "comment"}],
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.author) for record in result.records] == [
        ("parent", None)
    ]
    assert "commenter" not in result.to_json()


def test_import_does_not_promote_author_metadata_directly_in_data_mapping(
    tmp_path: Path,
) -> None:
    export = tmp_path / "data-mapping-metadata.json"
    export.write_text(
        json.dumps(
            {
                "title": "parent",
                "url": "https://channels.weixin.qq.com/p",
                "data": {"author": "metadata author"},
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.author) for record in result.records] == [
        ("parent", None)
    ]
    assert "metadata author" not in result.to_json()


@pytest.mark.parametrize("wrapper", ("data", "result"))
def test_import_generic_wrapper_requires_strong_video_identity(
    tmp_path: Path, wrapper: str
) -> None:
    export = tmp_path / f"{wrapper}-identity.json"
    export.write_text(
        json.dumps(
            {
                wrapper: [
                    {"author": "wrapper metadata"},
                    {
                        "title": "real video",
                        "url": "https://channels.weixin.qq.com/real-video",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.original_url) for record in result.records] == [
        ("real video", "https://channels.weixin.qq.com/real-video")
    ]
    assert "wrapper metadata" not in result.to_json()


def test_import_requires_safe_weak_identity_in_explicit_video_collection(
    tmp_path: Path,
) -> None:
    export = tmp_path / "video-collection-identity.json"
    export.write_text(
        json.dumps(
            {
                "title": "parent",
                "url": "https://channels.weixin.qq.com/p",
                "videos": [
                    {"author": "author only"},
                    {"desc": "description only"},
                    {"title": "title only"},
                    {"url": "https://channels.weixin.qq.com/url-only"},
                    {"title": "safe video", "author": "safe author"},
                ],
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.author) for record in result.records] == [
        ("parent", None),
        ("safe video", "safe author"),
    ]
    serialized = result.to_json()
    for unsafe_value in (
        "author only",
        "description only",
        "title only",
        "url-only",
    ):
        assert unsafe_value not in serialized


def test_import_keeps_weak_record_directly_in_arbitrarily_nested_video_collection(
    tmp_path: Path,
) -> None:
    export = tmp_path / "deep-video-collection.json"
    export.write_text(
        json.dumps(
            {
                "title": "父主题",
                "url": "https://channels.weixin.qq.com/parent",
                "data": {
                    "archive": {
                        "unexpected": {
                            "videos": [
                                {"title": "深层集合视频", "author": "公开视频作者"}
                            ]
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    result = import_wx_channel_topic_export(export)

    assert [(record.title, record.author) for record in result.records] == [
        ("父主题", None),
        ("深层集合视频", "公开视频作者"),
    ]


def test_topic_import_rejects_symlinked_export_and_parent_directory(
    tmp_path: Path,
) -> None:
    """Resolving first must not erase evidence that the supplied path used a symlink."""
    real_directory = tmp_path / "real"
    real_directory.mkdir()
    export = real_directory / "topics.json"
    export.write_text(
        json.dumps([{"title": "公开选题", "author": "公开作者"}]),
        encoding="utf-8",
    )
    export_link = tmp_path / "topics-link.json"
    parent_link = tmp_path / "linked-parent"
    try:
        export_link.symlink_to(export)
        parent_link.symlink_to(real_directory, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable in this test environment")

    with pytest.raises(WxChannelTopicImportError, match="symlink"):
        import_wx_channel_topic_export(export_link)
    with pytest.raises(WxChannelTopicImportError, match="symlink"):
        import_wx_channel_topic_export(parent_link / export.name)


def test_cli_output_failure_has_stable_path_free_error(tmp_path: Path) -> None:
    output_directory = tmp_path / "existing-directory"
    output_directory.mkdir()
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.wx_channel_topic_import",
            str(FIXTURES / "links.txt"),
            "--output",
            str(output_directory),
        ],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=False,
    )

    assert process.returncode == 3
    assert process.stderr == "error: output write failed\n"
    assert "Traceback" not in process.stderr
    assert str(tmp_path) not in process.stderr
