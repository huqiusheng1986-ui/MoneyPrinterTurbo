from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.services.benchmark_complete_topic_catalog import (
    CatalogExchangeError,
    build_catalog_from_topic_import,
    build_catalog_from_public_ui_observation,
    classify_medical_risk,
    gate_for_production,
    load_complete_topic_catalog,
    validate_original_adjacent_rewrite,
)
from app.services.wx_channel_topic_import import import_wx_channel_topic_export


FIXTURES = Path(__file__).parents[1] / "fixtures" / "wx_channel"
SEED = (
    Path(__file__).parents[2]
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)
UI_OBSERVATION = SEED.with_name("public-ui-observation-20260826.json")


def _v2_count_fields(search_index_video_count: int) -> dict[str, object]:
    return {
        "schema": "benchmark-complete-topic-catalog-v2",
        "search_index_video_count": search_index_video_count,
        "search_index_video_count_evidence": {
            "kind": "search_index_video_count",
            "observed_at": "2026-08-26T19:04:12+08:00",
            "source_file": "public-ui-observation.json",
            "source_sha256": "a" * 64,
        },
        "account_original_content_count": None,
        "account_original_content_count_evidence": None,
    }


def test_seed_is_an_incomplete_observation_of_all_currently_indexed_titles() -> None:
    """Catches confusing the 88-video search index with the 79-original label."""
    catalog = load_complete_topic_catalog(SEED)

    assert catalog.target_account == "心上解忧铺减脂观"
    assert catalog.search_index_video_count == 88
    assert catalog.search_index_video_count_evidence["kind"] == "search_index_video_count"
    assert catalog.account_original_content_count == 79
    assert (
        catalog.account_original_content_count_evidence["kind"]
        == "account_original_content_count"
    )
    assert catalog.collected_count == 88
    assert catalog.is_complete is False
    assert len(catalog.topics) == 88
    assert all(topic.observation_kind == "seed_observation" for topic in catalog.topics)
    assert all(topic.source_evidence for topic in catalog.topics)


def test_public_ui_observation_builds_the_88_title_catalog_without_overclaiming() -> (
    None
):
    """Catches dropping public titles or calling hash-only UI evidence cryptographic proof."""
    observation = json.loads(UI_OBSERVATION.read_text(encoding="utf-8"))

    catalog = build_catalog_from_public_ui_observation(UI_OBSERVATION)

    assert observation["account_claims"] == {
        "search_index_video_count": 88,
        "account_original_content_count": 79,
    }
    assert observation["bottom_reached"] is True
    assert catalog.search_index_video_count == 88
    assert catalog.account_original_content_count == 79
    assert catalog.collected_count == 88
    assert catalog.is_complete is False
    assert len({topic.normalized_title for topic in catalog.topics}) == 88
    assert catalog.topics[7].source_topic_id == "topic-seed-06"
    assert catalog.topics[-1].raw_title == "天天喊着减肥，你真的是在减肥吗？"
    assert catalog.to_dict() == load_complete_topic_catalog(SEED).to_dict()
    assert all(
        topic.source_evidence[0]["source_file"] == UI_OBSERVATION.name
        for topic in catalog.topics
    )


def test_public_ui_observation_round_trips_distinct_search_and_original_counts(
    tmp_path: Path,
) -> None:
    """The v2 exchange must not collapse the 88 search count into the 79 original count."""
    catalog = build_catalog_from_public_ui_observation(UI_OBSERVATION)

    assert catalog.schema == "benchmark-complete-topic-catalog-v2"
    assert catalog.search_index_video_count == 88
    assert catalog.search_index_video_count_evidence["kind"] == "search_index_video_count"
    assert catalog.account_original_content_count == 79
    assert (
        catalog.account_original_content_count_evidence["kind"]
        == "account_original_content_count"
    )
    assert catalog.is_complete is False

    destination = tmp_path / "catalog-v2.json"
    destination.write_text(catalog.to_json(), encoding="utf-8")

    assert load_complete_topic_catalog(destination).to_dict() == catalog.to_dict()


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        (
            lambda payload: payload.pop("account_original_content_count"),
            "account original content count",
        ),
        (
            lambda payload: payload.update(account_original_content_count=89),
            "account original content count",
        ),
        (
            lambda payload: payload.update(search_index_video_count=True),
            "search index video count",
        ),
    ],
)
def test_catalog_v2_fails_closed_for_missing_conflicting_or_invalid_dual_counts(
    tmp_path: Path, mutation: object, error: str
) -> None:
    """Each independent account claim needs a typed, non-conflicting v2 binding."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["schema"] = "benchmark-complete-topic-catalog-v2"
    payload["search_index_video_count"] = 88
    payload["search_index_video_count_evidence"] = {
        "kind": "search_index_video_count",
        "observed_at": "2026-08-26T19:04:12+08:00",
        "source_file": UI_OBSERVATION.name,
        "source_sha256": "e00c5305e8b03ca80da1158d99685eacae5e40ba45181df7ee4b480470c04f3c",
    }
    payload["account_original_content_count"] = 79
    payload["account_original_content_count_evidence"] = {
        "kind": "account_original_content_count",
        "observed_at": "2026-08-26T19:04:12+08:00",
        "source_file": UI_OBSERVATION.name,
        "source_sha256": "e00c5305e8b03ca80da1158d99685eacae5e40ba45181df7ee4b480470c04f3c",
    }
    mutation(payload)  # type: ignore[operator]
    path = tmp_path / "invalid-counts.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match=error):
        load_complete_topic_catalog(path)


def test_public_ui_topic_ids_follow_normalized_titles_not_row_positions(
    tmp_path: Path,
) -> None:
    """Inserting or reordering UI rows must not silently reassign a legacy topic ID."""
    payload = json.loads(UI_OBSERVATION.read_text(encoding="utf-8"))
    original = build_catalog_from_public_ui_observation(UI_OBSERVATION)
    payload["topics"] = list(reversed(payload["topics"]))
    for row_number, topic in enumerate(payload["topics"], start=1):
        topic["row_number"] = row_number
    reordered_path = tmp_path / "reordered-ui-observation.json"
    reordered_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    reordered = build_catalog_from_public_ui_observation(reordered_path)
    original_ids = {
        topic.normalized_title: topic.source_topic_id for topic in original.topics
    }
    reordered_ids = {
        topic.normalized_title: topic.source_topic_id for topic in reordered.topics
    }

    assert reordered_ids == original_ids
    assert reordered_ids["决定减肥前最应该做的是什么?"] == "topic-seed-06"


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        (lambda payload: payload.update(bottom_reached=False), "UI observation"),
        (
            lambda payload: payload["topics"].pop(),
            "UI observation",
        ),
        (
            lambda payload: payload["topics"][1].update(
                raw_title=payload["topics"][0]["raw_title"]
            ),
            "UI observation",
        ),
    ],
)
def test_public_ui_observation_fails_closed_on_incomplete_or_duplicate_evidence(
    tmp_path: Path, mutation: object, error: str
) -> None:
    payload = json.loads(UI_OBSERVATION.read_text(encoding="utf-8"))
    mutation(payload)  # type: ignore[operator]
    path = tmp_path / "unsafe-ui-observation.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match=error):
        build_catalog_from_public_ui_observation(path)


def test_import_build_preserves_raw_title_and_records_normalized_duplicates() -> None:
    """Catches deleting a duplicate observation instead of retaining an audit trail."""
    imported = import_wx_channel_topic_export(FIXTURES / "duplicate-titles.json")

    catalog = build_catalog_from_topic_import(
        imported, target_account="心上解忧铺减脂观", search_index_video_count=77
    )

    assert catalog.search_index_video_count == 77
    assert (
        catalog.search_index_video_count_evidence["kind"]
        == "operator_supplied_search_index_video_count"
    )
    assert catalog.collected_count == 1
    assert catalog.topics[0].raw_title == "减肥 的 四个观察"
    assert catalog.topics[0].normalized_title == "减肥的四个观察"
    assert len(catalog.duplicate_audit) == 1
    assert catalog.duplicate_audit[0].raw_title == "减肥的 四个观察"
    assert catalog.is_complete is False


def test_import_builder_rejects_legacy_ambiguous_advertised_total() -> None:
    """An old total cannot be silently relabelled as a search-index count."""
    imported = import_wx_channel_topic_export(FIXTURES / "duplicate-titles.json")

    with pytest.raises(
        CatalogExchangeError,
        match="advertised_total is ambiguous; use search_index_video_count",
    ):
        build_catalog_from_topic_import(
            imported, target_account="心上解忧铺减脂观", advertised_total=79
        )


def test_complete_claim_requires_unique_records_with_evidence(tmp_path: Path) -> None:
    """Catches marking a count match complete when the retained records lack evidence."""
    payload = {
        **_v2_count_fields(1),
        "target_account": "心上解忧铺减脂观",
        "collected_count": 1,
        "is_complete": True,
        "topics": [
            {
                "source_topic_id": "topic-1",
                "raw_title": "体重记录的日常观察",
                "normalized_title": "体重记录的日常观察",
                "observation_kind": "imported_record",
                "source_evidence": [],
            }
        ],
        "duplicate_audit": [],
    }
    path = tmp_path / "unsafe-complete.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="evidence"):
        load_complete_topic_catalog(path)


def test_complete_claim_requires_imported_records_not_seed_observations(
    tmp_path: Path,
) -> None:
    """Catches converting all seed observations into proof that a catalog is complete."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["topics"] = payload["topics"][:15]
    payload["search_index_video_count"] = 15
    payload["account_original_content_count"] = 15
    payload["collected_count"] = 15
    payload["is_complete"] = True
    path = tmp_path / "seed-is-not-complete.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="complete"):
        load_complete_topic_catalog(path)


@pytest.mark.parametrize(
    ("title", "risk"),
    [
        ("司美格鲁肽剂量怎么加", "red"),
        ("减肥药每天的用量", "red"),
        ("保证一个月有效", "red"),
        ("七天快速减重方法", "yellow"),
        ("减重时多久不吃东西才会开始消耗脂肪？", "yellow"),
        ("提高基础代谢的饮食安排", "yellow"),
        ("为什么三伏天是减脂的黄金期？", "yellow"),
        ("记录围度变化的日常方法", "green"),
    ],
)
def test_medical_risk_classification_is_deterministic_and_conservative(
    title: str, risk: str
) -> None:
    """Catches downgrading drugs, rapid loss, fasting, or metabolism claims to green."""
    assert classify_medical_risk(title) == risk


def test_catalog_rejects_a_collected_count_that_does_not_match_unique_topics(
    tmp_path: Path,
) -> None:
    """Catches treating an advertised or copied count as the number actually collected."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["collected_count"] = 77
    path = tmp_path / "wrong-collected-count.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="collected count"):
        load_complete_topic_catalog(path)


def test_production_gate_blocks_a_red_catalog_topic_even_with_a_rewrite(
    tmp_path: Path,
) -> None:
    """Catches producing a red source topic through a formally different rewrite."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["topics"][0]["raw_title"] = "吃减肥药的剂量建议"
    payload["topics"][0]["normalized_title"] = "吃减肥药的剂量建议"
    path = tmp_path / "red-catalog.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    catalog = load_complete_topic_catalog(path)
    rewrite = validate_original_adjacent_rewrite(
        _valid_rewrite_payload(catalog.topics[0].source_topic_id), catalog=catalog
    )

    decision = gate_for_production(catalog, rewrite)

    assert decision.allowed is False
    assert decision.reason == "red_medical_risk"


def test_original_adjacent_rewrite_requires_difference_and_prohibited_similarities() -> (
    None
):
    """Catches accepting a source-adjacent rewrite without an anti-copying record."""
    catalog = load_complete_topic_catalog(SEED)
    source = catalog.topics[1]
    record = validate_original_adjacent_rewrite(
        _valid_rewrite_payload(source.source_topic_id), catalog=catalog
    )

    assert record.source_topic_id == source.source_topic_id
    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(
            record.to_dict() | {"rewritten_title": source.raw_title},
            catalog=catalog,
        )


def test_catalog_cli_copies_the_incomplete_seed_without_contacting_any_service(
    tmp_path: Path,
) -> None:
    """Catches a CLI seed command that does not emit the validated local exchange."""
    output = tmp_path / "seed.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.benchmark_complete_topic_catalog",
            "seed",
            "--output",
            str(output),
        ],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=False,
    )

    assert process.returncode == 0, process.stderr
    assert json.loads(output.read_text(encoding="utf-8"))["is_complete"] is False


def test_catalog_cli_builds_an_incomplete_exchange_from_a_local_import(
    tmp_path: Path,
) -> None:
    """Catches a CLI that bypasses the read-only local topic importer."""
    output = tmp_path / "imported-catalog.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.benchmark_complete_topic_catalog",
            "from-import",
            str(FIXTURES / "duplicate-titles.json"),
            "--target-account",
            "心上解忧铺减脂观",
            "--search-index-video-count",
            "77",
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
    assert payload["search_index_video_count"] == 77
    assert payload["collected_count"] == 1
    assert payload["is_complete"] is False


def test_catalog_cli_rejects_legacy_ambiguous_advertised_total(tmp_path: Path) -> None:
    """The removed flag must fail closed rather than change the count's meaning."""
    output = tmp_path / "legacy-imported-catalog.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.benchmark_complete_topic_catalog",
            "from-import",
            str(FIXTURES / "duplicate-titles.json"),
            "--target-account",
            "心上解忧铺减脂观",
            "--advertised-total",
            "79",
            "--output",
            str(output),
        ],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=False,
    )

    assert process.returncode == 2
    assert "--advertised-total is ambiguous; use --search-index-video-count" in process.stderr
    assert output.exists() is False


def test_complete_claim_rejects_minimal_or_reused_local_import_evidence(
    tmp_path: Path,
) -> None:
    """Catches treating a label or a copied source row as proof of unique public records."""
    payload = {
        **_v2_count_fields(2),
        "target_account": "心上解忧铺减脂观",
        "collected_count": 2,
        "is_complete": True,
        "topics": [
            {
                "source_topic_id": "topic-one",
                "raw_title": "日常体重记录",
                "normalized_title": "日常体重记录",
                "observation_kind": "imported_record",
                "source_evidence": [{"kind": "local_wx_channel_import"}],
            },
            {
                "source_topic_id": "topic-two",
                "raw_title": "日常围度记录",
                "normalized_title": "日常围度记录",
                "observation_kind": "imported_record",
                "source_evidence": [{"kind": "local_wx_channel_import"}],
            },
        ],
        "duplicate_audit": [],
    }
    path = tmp_path / "minimal-evidence.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="evidence"):
        load_complete_topic_catalog(path)

    source_evidence = {
        "kind": "local_wx_channel_import",
        "source_file": "public-export.json",
        "source_sha256": "a" * 64,
        "export_format": "json",
        "row_numbers": [1],
    }
    payload["topics"][0]["source_evidence"] = [source_evidence]
    payload["topics"][1]["source_evidence"] = [source_evidence]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="complete"):
        load_complete_topic_catalog(path)


def test_complete_claim_accepts_unique_full_local_import_provenance(
    tmp_path: Path,
) -> None:
    """Catches a completeness rule so strict that a genuinely audited import cannot finish."""
    payload = {
        **_v2_count_fields(2),
        "target_account": "心上解忧铺减脂观",
        "collected_count": 2,
        "is_complete": True,
        "topics": [
            {
                "source_topic_id": "topic-one",
                "raw_title": "日常体重记录",
                "normalized_title": "日常体重记录",
                "observation_kind": "imported_record",
                "source_evidence": [
                    {
                        "kind": "local_wx_channel_import",
                        "source_file": "public-export.json",
                        "source_sha256": "a" * 64,
                        "export_format": "json",
                        "row_numbers": [1],
                    }
                ],
            },
            {
                "source_topic_id": "topic-two",
                "raw_title": "日常围度记录",
                "normalized_title": "日常围度记录",
                "observation_kind": "imported_record",
                "source_evidence": [
                    {
                        "kind": "local_wx_channel_import",
                        "source_file": "public-export.json",
                        "source_sha256": "a" * 64,
                        "export_format": "json",
                        "row_numbers": [2],
                    }
                ],
            },
        ],
        "duplicate_audit": [],
    }
    path = tmp_path / "complete.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    catalog = load_complete_topic_catalog(path)

    assert catalog.is_complete is True


@pytest.mark.parametrize(
    ("title", "risk"),
    [
        ("司·美格鲁肽", "red"),
        ("剂/量怎么用", "red"),
        ("保—证有效", "red"),
        ("快-速减肥", "yellow"),
        ("断·食安排", "yellow"),
        ("消耗/脂肪", "yellow"),
        ("基\u0301础代谢", "yellow"),
    ],
)
def test_medical_risk_normalizes_unicode_and_punctuation_evasion(
    title: str, risk: str
) -> None:
    """Catches punctuation or combining marks downgrading unsafe wording to green."""
    assert classify_medical_risk(title) == risk


def test_duplicate_audit_must_match_the_normalized_merge_target(tmp_path: Path) -> None:
    """Catches an unrelated raw title being falsely recorded as a merge."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["duplicate_audit"] = [
        {
            "raw_title": "完全不相同的题目",
            "normalized_title": "完全不相同的题目",
            "merged_into_topic_id": payload["topics"][0]["source_topic_id"],
            "source_evidence": [
                {"kind": "seed_observation", "observed_at": "2026-08-25T00:00:00+08:00"}
            ],
        }
    ]
    path = tmp_path / "unrelated-merge.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(CatalogExchangeError, match="duplicate audit"):
        load_complete_topic_catalog(path)


def _valid_rewrite_payload(topic_id: str) -> dict[str, object]:
    return {
        "source_topic_id": topic_id,
        "rewritten_angle": "把问题改为一周内可观察的生活信号",
        "rewritten_title": "一周自查：体重之外还可以记录什么",
        "sufficiently_different_reason": "从原题的结果判断改为记录设计，并采用完全新写的日常观察路径。",
        "difference_details": {
            "new_audience_or_problem": "面向需要建立日常观察习惯、而非追求短期结果的成年人。",
            "new_outline": "先解释记录目的，再列出三个非体重信号，最后给出每周复盘问题。",
            "new_treatment": "使用原创清单和反思提问，不使用来源的叙事、口头禅或镜头组织。",
        },
        "prohibited_similarities": [
            "source scripts",
            "source structure",
            "source wording",
            "source thumbnails",
            "source characters",
            "source brand identity",
            "source media",
        ],
    }


def test_rewrite_must_bind_an_existing_topic_and_substantive_differences() -> None:
    """Catches detached IDs and generic anti-copying declarations entering production."""
    catalog = load_complete_topic_catalog(SEED)
    payload = _valid_rewrite_payload(catalog.topics[0].source_topic_id)

    record = validate_original_adjacent_rewrite(payload, catalog=catalog)
    assert record.source_topic_id == catalog.topics[0].source_topic_id

    with pytest.raises(CatalogExchangeError, match="source topic id"):
        validate_original_adjacent_rewrite(
            payload | {"source_topic_id": "topic-not-in-catalog"}, catalog=catalog
        )
    with pytest.raises(CatalogExchangeError, match="difference"):
        validate_original_adjacent_rewrite(
            payload
            | {
                "difference_details": {
                    "new_audience_or_problem": "新",
                    "new_outline": "新",
                    "new_treatment": "新",
                }
            },
            catalog=catalog,
        )


def test_production_gate_rejects_caller_supplied_nonpersistent_approval() -> None:
    """Catches any caller-filled object bypassing the persisted trust boundary."""
    catalog = load_complete_topic_catalog(SEED)
    yellow_topic = next(topic for topic in catalog.topics if "黄金" in topic.raw_title)
    rewrite = validate_original_adjacent_rewrite(
        _valid_rewrite_payload(yellow_topic.source_topic_id), catalog=catalog
    )
    assert gate_for_production(catalog, rewrite).allowed is False
    assert (
        gate_for_production(
            catalog,
            rewrite,
            {"approval_id": "approval-20260826-001"},  # type: ignore[arg-type]
        ).allowed
        is False
    )
    assert (
        gate_for_production(
            catalog,
            rewrite,
            "approval-20260826-001",
        ).allowed
        is False
    )


def test_production_gate_allows_a_green_catalog_topic_with_a_bound_rewrite() -> None:
    """Catches requiring medical approval for a non-medical topic after rewrite binding."""
    catalog = load_complete_topic_catalog(SEED)
    topic = next(
        topic
        for topic in catalog.topics
        if classify_medical_risk(topic.raw_title) == "green"
    )
    rewrite = validate_original_adjacent_rewrite(
        _valid_rewrite_payload(topic.source_topic_id), catalog=catalog
    )

    decision = gate_for_production(catalog, rewrite)

    assert decision.allowed is True
    assert decision.reason == "green_no_medical_approval_required"


@pytest.mark.parametrize(
    ("title", "risk"),
    [
        ("断🔥食安排", "yellow"),
        ("司🔥美格鲁肽怎么用", "red"),
        ("快\u200b速🧨减肥", "yellow"),
    ],
)
def test_medical_risk_discards_unicode_symbols_emoji_and_invisibles(
    title: str, risk: str
) -> None:
    """Catches symbol and emoji insertion bypassing the conservative risk scan."""
    assert classify_medical_risk(title) == risk


def test_yellow_gate_stays_blocked_with_any_self_asserted_registry_or_approval(
    tmp_path: Path,
) -> None:
    """Catches unverified local registry/approval artifacts being treated as authorization."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(topic for topic in catalog.topics if "黄金" in topic.raw_title)
    rewrite = validate_original_adjacent_rewrite(
        _valid_rewrite_payload(source.source_topic_id), catalog=catalog
    )
    registry = tmp_path / "trusted-medical-reviewers-v1.json"
    approvals = tmp_path / "medical-approvals"
    approvals.mkdir()
    registry.write_text(
        json.dumps(
            {
                "reviewers": [
                    {
                        "identity": "someone-claimed-to-review",
                        "fingerprint": "b" * 64,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (approvals / "approval-20260826-001.json").write_text(
        json.dumps(
            {
                "outcome": "approved",
                "reviewer": "胡秋生",
                "subject_hash": "a" * 64,
                "checksum": "a" * 64,
            }
        ),
        encoding="utf-8",
    )

    decision = gate_for_production(catalog, rewrite, "approval-20260826-001")

    assert decision.allowed is False
    assert (
        decision.reason == "yellow_external_verifiable_signature_integration_required"
    )


@pytest.mark.parametrize(
    "source_title",
    [
        "这是一个需要完整复制的原始减脂标题内容",
        "这份内容需要完整复制原始减脂标题结构",
    ],
)
@pytest.mark.parametrize("replacement_interval", range(3, 7))
@pytest.mark.parametrize("starts_with_replacement", [False, True])
def test_rewrite_rejects_near_full_copy_with_regular_replacements(
    tmp_path: Path,
    source_title: str,
    replacement_interval: int,
    starts_with_replacement: bool,
) -> None:
    """Catches periodic substitutions that retain the source wording skeleton."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["topics"][0]["raw_title"] = source_title
    payload["topics"][0]["normalized_title"] = source_title
    catalog_path = tmp_path / "replacement-copy-source.json"
    catalog_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    catalog = load_complete_topic_catalog(catalog_path)
    replacement_offset = 0 if starts_with_replacement else replacement_interval - 1
    copied = "".join(
        "新" if index % replacement_interval == replacement_offset else character
        for index, character in enumerate(source_title)
    )
    rewrite = _valid_rewrite_payload(catalog.topics[0].source_topic_id)
    rewrite["rewritten_title"] = copied

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


@pytest.mark.parametrize(
    ("source_topic_id", "source_text"),
    [
        ("topic-seed-11", "减肥的几个真相"),
        ("topic-seed-08", "少吃也瘦不下来"),
    ],
)
@pytest.mark.parametrize("replacement_interval", range(3, 7))
def test_rewrite_rejects_short_copy_with_regular_replacements(
    source_topic_id: str, source_text: str, replacement_interval: int
) -> None:
    """Catches periodic substitutions bypassing the short-title thresholds."""
    catalog = load_complete_topic_catalog(SEED)
    copied = "".join(
        "新" if (index + 1) % replacement_interval == 0 else character
        for index, character in enumerate(source_text)
    )
    rewrite = _valid_rewrite_payload(source_topic_id)
    rewrite["rewritten_title"] = copied

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


@pytest.mark.parametrize(
    ("source_topic_id", "source_text"),
    [
        ("topic-seed-11", "减肥的几个真相"),
        ("topic-seed-08", "少吃也瘦不下来"),
    ],
)
@pytest.mark.parametrize("insertion_interval", range(2, 7))
def test_rewrite_rejects_short_copy_with_regular_insertions(
    source_topic_id: str, source_text: str, insertion_interval: int
) -> None:
    """Catches dense filler insertions bypassing the short-title thresholds."""
    catalog = load_complete_topic_catalog(SEED)
    copied = "".join(
        character + ("新" if (index + 1) % insertion_interval == 0 else "")
        for index, character in enumerate(source_text)
    )
    rewrite = _valid_rewrite_payload(source_topic_id)
    rewrite["rewritten_title"] = copied

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


@pytest.mark.parametrize("insertion_interval", range(2, 7))
def test_rewrite_rejects_near_full_copy_with_regular_insertions(
    tmp_path: Path, insertion_interval: int
) -> None:
    """Catches filler insertions that retain every source character in order."""
    source_title = "这是一个需要完整复制的原始减脂标题内容"
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["topics"][0]["raw_title"] = source_title
    payload["topics"][0]["normalized_title"] = source_title
    catalog_path = tmp_path / "copy-source.json"
    catalog_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    catalog = load_complete_topic_catalog(catalog_path)
    copied = "".join(
        character + ("新" if (index + 1) % insertion_interval == 0 else "")
        for index, character in enumerate(source_title)
    )
    rewrite = _valid_rewrite_payload(catalog.topics[0].source_topic_id)
    rewrite["rewritten_title"] = copied

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


@pytest.mark.parametrize(
    "rewritten_title",
    [
        "久坐上班族的周度记录法：用睡眠、精力和腰围复盘生活节奏",
        "久坐上班族如何用睡眠精力腰围复盘一周生活",
    ],
)
def test_rewrite_allows_a_genuinely_different_long_title_on_a_related_theme(
    rewritten_title: str,
) -> None:
    """Catches treating any long title on the same broad theme as a near-copy."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(
        topic
        for topic in catalog.topics
        if topic.raw_title == "减肥时比起掉秤，那些微小的坚持更应该被看见！"
    )
    rewrite = _valid_rewrite_payload(source.source_topic_id)
    rewrite["rewritten_title"] = rewritten_title

    record = validate_original_adjacent_rewrite(rewrite, catalog=catalog)

    assert record.rewritten_title == rewritten_title


def test_rewrite_rejects_a_short_source_title_after_normalization() -> None:
    """Catches exact short-title copies hidden behind ordinary spacing."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(
        topic for topic in catalog.topics if topic.raw_title == "少吃也瘦不下来？"
    )
    rewrite = _valid_rewrite_payload(source.source_topic_id)
    rewrite["rewritten_title"] = " 少吃 也 瘦不 下来？ "

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


def test_rewrite_rejects_short_title_copy_with_an_inserted_character() -> None:
    """Catches a near-copy of a short title that adds one harmless character."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(
        topic for topic in catalog.topics if topic.raw_title == "少吃也瘦不下来？"
    )
    rewrite = _valid_rewrite_payload(source.source_topic_id)
    rewrite["rewritten_title"] = "少吃也总瘦不下来？"

    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(rewrite, catalog=catalog)


def test_rewrite_allows_a_specific_noncopying_angle_for_a_short_source_title() -> None:
    """Catches short-title anti-copying rules rejecting a genuinely different angle."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(
        topic for topic in catalog.topics if topic.raw_title == "少吃也瘦不下来？"
    )
    rewrite = _valid_rewrite_payload(source.source_topic_id)
    rewrite["rewritten_title"] = "加班族晚餐记录的三步法"

    record = validate_original_adjacent_rewrite(rewrite, catalog=catalog)

    assert record.rewritten_title == "加班族晚餐记录的三步法"


def test_production_gate_uses_the_highest_risk_in_actual_rewrite_fields() -> None:
    """Catches a green source authorizing red or yellow production wording after rewrite."""
    catalog = load_complete_topic_catalog(SEED)
    source = next(
        topic
        for topic in catalog.topics
        if classify_medical_risk(topic.raw_title) == "green"
    )
    red = _valid_rewrite_payload(source.source_topic_id)
    red["rewritten_title"] = "司🔥美格鲁肽的日常安排"
    red_rewrite = validate_original_adjacent_rewrite(red, catalog=catalog)
    yellow = _valid_rewrite_payload(source.source_topic_id)
    yellow["difference_details"] = {
        **yellow["difference_details"],
        "new_treatment": "围绕断🔥食安排的观察方式，给出原创的每周反思问题。",
    }
    yellow_rewrite = validate_original_adjacent_rewrite(yellow, catalog=catalog)

    assert gate_for_production(catalog, red_rewrite).risk == "red"
    assert gate_for_production(catalog, red_rewrite).allowed is False
    assert gate_for_production(catalog, yellow_rewrite).risk == "yellow"
    assert gate_for_production(catalog, yellow_rewrite).allowed is False
