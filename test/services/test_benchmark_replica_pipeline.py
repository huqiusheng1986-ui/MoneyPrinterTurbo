from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.services.benchmark_replica_pipeline import (
    PipelineError,
    run_benchmark_replica_pipeline,
)
from app.services.benchmark_topic_catalog import load_benchmark_catalog


SUPPORT = "连续数日形成的变化走向通常比单次读数更有解释力。"


def _topic(
    title: str,
    abstract_topic: str,
    metric: int,
) -> dict[str, object]:
    return {
        "title": title,
        "duration": "00:45",
        "public_metric": metric,
        "abstract_topic": abstract_topic,
        "source_label": "公开账号页可见条目",
        "observed_at": "2026-08-24T08:00:00+08:00",
    }


def _catalog(tmp_path: Path, topics: list[dict[str, object]]):
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {"schema": "benchmark-topic-catalog-v1", "topics": topics},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return load_benchmark_catalog(path)


def _authoring(title: str = "先看连续变化再理解秤上数字") -> dict[str, object]:
    snapshot = f"日常体重会出现短时起伏。{SUPPORT}"
    evidence = {
        "title": "Synthetic evidence fixture",
        "publisher": "World Health Organization",
        "url": "https://www.who.int/news-room/fact-sheets/detail/healthy-diet",
        "published_at": "2024-01-01",
        "source_snapshot": snapshot,
        "source_snapshot_hash": hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        "verification_status": "verified",
        "checked_by": "codex-evidence-precheck",
        "checked_at": "2026-08-24T00:00:00+00:00",
        "supporting_passages": [SUPPORT],
        "human_medical_review_required": True,
        "medical_review_status": "pending",
        "medical_review_receipt": None,
        "source_kind": "independent_authority",
    }
    claims = [
        "先固定每天记录体重的时间。",
        "一次读数只代表当下的总重量。",
        "短时起伏可能来自身体水分变化。",
        "胃肠内容物也会改变秤上读数。",
        "连续记录更适合观察个人走向。",
        "异常的大幅变化需要专业人员评估。",
    ]
    return {
        "evidence": [evidence],
        "cards": {
            "public_title": title,
            "target_duration_seconds": 35,
            "items": [
                {
                    "claim": claim,
                    "evidence_index": 0,
                    "supporting_passage": SUPPORT,
                }
                for claim in claims
            ],
        },
        "benchmark_texts": ["体重突然上涨是否等于长胖"],
    }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_pipeline_selects_highest_ranked_safe_topic_and_excludes_red(tmp_path: Path):
    """A red metric winner or selecting a lower safe metric must fail this test."""
    source = _catalog(
        tmp_path,
        [
            _topic("承诺快速减重效果", "快速减重承诺", 999),
            _topic("安全高分主题", "安全高分抽象主题", 20),
            _topic("安全低分主题", "安全低分抽象主题", 10),
        ],
    )
    authoring = {
        "快速减重承诺": _authoring(),
        "安全高分抽象主题": _authoring(),
        "安全低分抽象主题": _authoring(),
    }

    result = run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic=authoring,
        output_dir=tmp_path / "output",
    )

    pack = json.loads(result.review_pack_path.read_text(encoding="utf-8"))
    selection = json.loads(
        (tmp_path / "output" / "selection-receipt-v1.json").read_text(encoding="utf-8")
    )
    assert result.selected_topic.abstract_topic == "安全高分抽象主题"
    assert pack["selected_topic"]["abstract_topic"] == "安全高分抽象主题"
    assert selection["excluded_red_topics"] == [
        {"abstract_topic": "快速减重承诺", "risk_flags": ["medical_red_risk"]}
    ]


def test_pipeline_discloses_when_a_safe_topic_is_explicitly_preferred(tmp_path: Path):
    """A lower-ranked controller choice must not be labelled as an automatic winner."""
    source = _catalog(
        tmp_path,
        [
            _topic("安全高分主题", "安全高分抽象主题", 20),
            _topic("明确指定主题", "明确指定抽象主题", 10),
        ],
    )

    result = run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"明确指定抽象主题": _authoring()},
        preferred_abstract_topic="明确指定抽象主题",
        output_dir=tmp_path / "output",
    )

    selection = json.loads(
        (result.output_dir / "selection-receipt-v1.json").read_text(encoding="utf-8")
    )
    assert selection["selection_policy"] == "explicit_preferred_safe_topic"
    assert result.selected_topic.abstract_topic == "明确指定抽象主题"


def test_pipeline_records_one_candidate_failure_and_continues_independently(
    tmp_path: Path,
):
    """One malformed authoring item must not prevent the next safe item from succeeding."""
    source = _catalog(
        tmp_path,
        [
            _topic("高分但稿件无效", "无效稿件", 20),
            _topic("次高分安全主题", "可用稿件", 10),
        ],
    )
    invalid = _authoring()
    invalid["cards"] = {**invalid["cards"], "items": invalid["cards"]["items"][:5]}

    result = run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"无效稿件": invalid, "可用稿件": _authoring()},
        output_dir=tmp_path / "output",
    )

    pack = json.loads(result.review_pack_path.read_text(encoding="utf-8"))
    assert result.selected_topic.abstract_topic == "可用稿件"
    assert len(pack["failures"]) == 1
    assert pack["failures"][0]["abstract_topic"] == "无效稿件"
    assert pack["failures"][0]["stage"] == "rewrite_validation"
    assert "卡片数量" in pack["failures"][0]["error"]


def test_pending_pack_binds_every_artifact_and_reruns_without_changes(tmp_path: Path):
    """Missing hashes, false review claims, MP4 output, or rewrites on rerun must fail."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    output = tmp_path / "output"
    arguments = {
        "source": source,
        "authoring_by_topic": {"安全抽象主题": _authoring()},
        "output_dir": output,
    }

    first = run_benchmark_replica_pipeline(**arguments)
    pack = json.loads(first.review_pack_path.read_text(encoding="utf-8"))
    before = {
        path.relative_to(output).as_posix(): (
            _file_sha256(path),
            path.stat().st_mtime_ns,
        )
        for path in output.rglob("*")
        if path.is_file()
    }

    assert first.status == "pending_human_review"
    assert pack["status"] == "pending_human_review"
    assert pack["automatic_publishing"] is False
    assert pack["publication_capability"] == "not_implemented"
    assert pack["draft"] is None
    assert not list(output.rglob("*.mp4"))
    assert pack["originality_receipt"]["approved"] is True
    assert pack["medical_evidence_receipt"]["status"] == "pending_human_review"

    evidence_receipt = json.loads(
        (output / pack["medical_evidence_receipt"]["path"]).read_text(encoding="utf-8")
    )
    assert evidence_receipt["checked_by"] == "codex-evidence-precheck"
    assert evidence_receipt["medical_review_status"] == "pending"
    assert len(evidence_receipt["claim_bindings"]) == 6
    assert all(
        binding["source_snapshot_sha256"]
        for binding in evidence_receipt["claim_bindings"]
    )

    expected_files = {
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file() and path.name != "review-pack-v1.json"
    }
    assert {item["path"] for item in pack["artifacts"]} == expected_files
    for artifact in pack["artifacts"]:
        path = output / artifact["path"]
        assert artifact["sha256"] == _file_sha256(path)
        assert artifact["bytes"] == path.stat().st_size

    second = run_benchmark_replica_pipeline(**arguments)
    after = {
        path.relative_to(output).as_posix(): (
            _file_sha256(path),
            path.stat().st_mtime_ns,
        )
        for path in output.rglob("*")
        if path.is_file()
    }
    assert second.status == "already_pending_human_review"
    assert after == before


def test_pipeline_refuses_to_overwrite_a_tampered_resume(tmp_path: Path):
    """A partial or modified prior run must require intervention, not silent replacement."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    output = tmp_path / "output"
    arguments = {
        "source": source,
        "authoring_by_topic": {"安全抽象主题": _authoring()},
        "output_dir": output,
    }
    run_benchmark_replica_pipeline(**arguments)
    brief = output / "rewrite-brief-v1.json"
    brief.write_text("tampered", encoding="utf-8")

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(**arguments)
    assert brief.read_text(encoding="utf-8") == "tampered"


def test_pipeline_cross_binds_review_pack_summary_to_canonical_artifacts(
    tmp_path: Path,
):
    """Rewriting only a pack summary must not survive an idempotent resume."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    output = tmp_path / "output"
    arguments = {
        "source": source,
        "authoring_by_topic": {"安全抽象主题": _authoring()},
        "output_dir": output,
    }
    run_benchmark_replica_pipeline(**arguments)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["public_title"] = "被单独篡改的摘要标题"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(**arguments)


def test_pipeline_requires_the_complete_receipt_set_on_resume(tmp_path: Path):
    """Deleting a required receipt and its manifest row must not look complete."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    output = tmp_path / "output"
    arguments = {
        "source": source,
        "authoring_by_topic": {"安全抽象主题": _authoring()},
        "output_dir": output,
    }
    run_benchmark_replica_pipeline(**arguments)
    missing = output / "originality-receipt-v1.json"
    missing.unlink()
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["artifacts"] = [
        item for item in pack["artifacts"] if item["path"] != missing.name
    ]
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(**arguments)


def test_pending_medical_receipt_cannot_be_relabelled_as_draft_ready(tmp_path: Path):
    """A pack status edit must not bypass the absence of human medical approval."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    output = tmp_path / "output"
    arguments = {
        "source": source,
        "authoring_by_topic": {"安全抽象主题": _authoring()},
        "output_dir": output,
    }
    run_benchmark_replica_pipeline(**arguments)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["status"] = "draft_ready_for_human_review"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(**arguments)
