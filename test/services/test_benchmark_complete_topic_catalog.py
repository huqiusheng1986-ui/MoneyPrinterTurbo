from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.services.benchmark_complete_topic_catalog import (
    CatalogExchangeError,
    MedicalApproval,
    build_catalog_from_topic_import,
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


def test_seed_is_an_incomplete_observation_of_the_fifteen_known_titles() -> None:
    """Catches representing the observed seed as the advertised 77-item catalog."""
    catalog = load_complete_topic_catalog(SEED)

    assert catalog.target_account == "心上解忧铺减脂观"
    assert catalog.advertised_total == 77
    assert catalog.advertised_total_evidence["kind"] == "account_page_claim"
    assert catalog.collected_count == 15
    assert catalog.is_complete is False
    assert len(catalog.topics) == 15
    assert all(topic.observation_kind == "seed_observation" for topic in catalog.topics)
    assert all(topic.source_evidence for topic in catalog.topics)


def test_import_build_preserves_raw_title_and_records_normalized_duplicates() -> None:
    """Catches deleting a duplicate observation instead of retaining an audit trail."""
    imported = import_wx_channel_topic_export(FIXTURES / "duplicate-titles.json")

    catalog = build_catalog_from_topic_import(
        imported, target_account="心上解忧铺减脂观", advertised_total=77
    )

    assert catalog.collected_count == 1
    assert catalog.topics[0].raw_title == "减肥 的 四个观察"
    assert catalog.topics[0].normalized_title == "减肥的四个观察"
    assert len(catalog.duplicate_audit) == 1
    assert catalog.duplicate_audit[0].raw_title == "减肥的 四个观察"
    assert catalog.is_complete is False


def test_complete_claim_requires_unique_records_with_evidence(tmp_path: Path) -> None:
    """Catches marking a count match complete when the retained records lack evidence."""
    payload = {
        "schema": "benchmark-complete-topic-catalog-v1",
        "target_account": "心上解忧铺减脂观",
        "advertised_total": 1,
        "advertised_total_evidence": {"kind": "account_page_claim"},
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


def test_complete_claim_requires_imported_records_not_seed_observations(tmp_path: Path) -> None:
    """Catches converting all seed observations into proof that a catalog is complete."""
    payload = json.loads(SEED.read_text(encoding="utf-8"))
    payload["advertised_total"] = 15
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


def test_production_gate_blocks_red_and_requires_matching_named_approval_for_yellow() -> None:
    """Catches producing medically sensitive topics on absent or reusable approval."""
    assert gate_for_production("吃减肥药的剂量建议").allowed is False
    yellow_title = "七天快速减重方法"
    assert gate_for_production(yellow_title).allowed is False
    assert gate_for_production(
        yellow_title,
        MedicalApproval(topic_id="other-topic", reviewer_name="王医生"),
    ).allowed is False
    assert gate_for_production(
        yellow_title,
        MedicalApproval(topic_id="topic-yellow", reviewer_name=" "),
        topic_id="topic-yellow",
    ).allowed is False

    decision = gate_for_production(
        yellow_title,
        MedicalApproval(
            topic_id="topic-yellow", reviewer_name="王医生", approved_risk="yellow"
        ),
        topic_id="topic-yellow",
    )
    assert decision.allowed is True
    assert decision.reason == "yellow_named_medical_approval"
    assert gate_for_production("记录围度变化的日常方法").allowed is True


def test_original_adjacent_rewrite_requires_difference_and_prohibited_similarities() -> None:
    """Catches accepting a source-adjacent rewrite without an anti-copying record."""
    record = validate_original_adjacent_rewrite(
        {
            "source_topic_id": "topic-1",
            "rewritten_angle": "以非体重信号的每周自查为中心",
            "rewritten_title": "一周自查：除了体重还能记录什么",
            "sufficiently_different_reason": "改为周度自查清单，不沿用原题的论证路径或表达。",
            "prohibited_similarities": [
                "source scripts",
                "source structure",
                "source wording",
                "source thumbnails",
                "source characters",
                "source brand identity",
                "source media",
            ],
        },
        source_raw_title="减肥减到多少算成功？看这4个指标就够了",
    )

    assert record.source_topic_id == "topic-1"
    with pytest.raises(CatalogExchangeError, match="rewritten title"):
        validate_original_adjacent_rewrite(
            record.to_dict() | {"rewritten_title": "减肥减到多少算成功？看这4个指标就够了"},
            source_raw_title="减肥减到多少算成功？看这4个指标就够了",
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
            "--advertised-total",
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
    assert payload["collected_count"] == 1
    assert payload["is_complete"] is False
