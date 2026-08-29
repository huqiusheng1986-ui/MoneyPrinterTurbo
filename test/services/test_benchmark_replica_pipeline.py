from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

from app.services.benchmark_replica_pipeline import (
    PipelineError,
    _safe_artifact_path,
    run_benchmark_replica_pipeline,
)
from app.services.benchmark_topic_catalog import load_benchmark_catalog
from app.services.wx_channel_benchmark_import import import_wx_channel_export


SUPPORT = "连续数日形成的变化走向通常比单次读数更有解释力。"
PRIOR_CANONICAL_PATHS = {
    "selection-receipt-v1.json": "prior-state/selection-receipt-v1.json",
    "rewrite-brief-v1.json": "prior-state/rewrite-brief-v1.json",
    "originality-receipt-v1.json": "prior-state/originality-receipt-v1.json",
    "medical-evidence-receipt-v1.json": (
        "prior-state/medical-evidence-receipt-v1.json"
    ),
}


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


def _reseal_pack(output: Path) -> None:
    pack_path = output / "review-pack-v1.json"
    manifest_path = output / "review-pack-manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["review_pack_sha256"] = _file_sha256(pack_path)
    manifest["review_pack_bytes"] = pack_path.stat().st_size
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _approve_authoring(
    pending: dict[str, object],
    review_subject_sha256: str,
    *,
    prior_pending_request_sha256: str | None = None,
    prior_pending_review_pack_sha256: str | None = None,
) -> dict[str, object]:
    assert (prior_pending_request_sha256 is None) is (
        prior_pending_review_pack_sha256 is None
    )
    approved = deepcopy(pending)
    for evidence in approved["evidence"]:
        evidence["medical_review_status"] = "approved"
        evidence["medical_review_receipt"] = {
            "receipt_id": "SYNTHETIC-TEST-ONLY",
            "reviewer": "synthetic-human-review-fixture",
            "reviewed_at": "2026-08-24T01:00:00+00:00",
            "review_subject_sha256": review_subject_sha256,
        }
        if prior_pending_request_sha256 is not None:
            evidence["medical_review_receipt"].update(
                {
                    "prior_pending_request_sha256": prior_pending_request_sha256,
                    "prior_pending_review_pack_sha256": (
                        prior_pending_review_pack_sha256
                    ),
                }
            )
    return approved


def _upgrade_approval(pending: dict[str, object], output: Path) -> dict[str, object]:
    evidence = json.loads(
        (output / "medical-evidence-receipt-v1.json").read_text(encoding="utf-8")
    )
    pack = json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))
    detached = json.loads(
        (output / "review-pack-manifest-v1.json").read_text(encoding="utf-8")
    )
    return _approve_authoring(
        pending,
        evidence["review_subject_sha256"],
        prior_pending_request_sha256=pack["request_sha256"],
        prior_pending_review_pack_sha256=detached["review_pack_sha256"],
    )


def _approved_output(tmp_path: Path) -> tuple[object, dict[str, object], Path]:
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    pending_output = tmp_path / "pending-subject"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=pending_output,
    )
    receipt = json.loads(
        (pending_output / "medical-evidence-receipt-v1.json").read_text(
            encoding="utf-8"
        )
    )
    approved = _approve_authoring(pending, receipt["review_subject_sha256"])
    output = tmp_path / "approved"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": approved},
        output_dir=output,
        fps=1,
    )
    return source, approved, output


def _upgraded_output(tmp_path: Path) -> tuple[object, dict[str, object], Path]:
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "upgraded"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    approved = _upgrade_approval(pending, output)
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": approved},
        output_dir=output,
        fps=1,
    )
    return source, approved, output


def _update_artifact_binding(
    pack: dict[str, object], output: Path, relative: str
) -> None:
    path = output / Path(relative)
    artifact = next(item for item in pack["artifacts"] if item["path"] == relative)
    artifact["sha256"] = _file_sha256(path)
    artifact["bytes"] = path.stat().st_size


def _rebind_transition_history(pack: dict[str, object], output: Path) -> None:
    _update_artifact_binding(pack, output, "transition-history-v1.json")
    history_artifact = next(
        item
        for item in pack["artifacts"]
        if item["path"] == "transition-history-v1.json"
    )
    pack["transition_history"] = {**history_artifact, "transition_count": 1}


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
    detached = json.loads(
        (output / "review-pack-manifest-v1.json").read_text(encoding="utf-8")
    )
    assert set(detached) == {
        "schema",
        "review_pack_path",
        "review_pack_sha256",
        "review_pack_bytes",
    }
    assert detached["schema"] == "benchmark-review-pack-detached-manifest-v1"
    assert detached["review_pack_path"] == "review-pack-v1.json"
    assert detached["review_pack_sha256"] == _file_sha256(
        output / "review-pack-v1.json"
    )
    assert (
        detached["review_pack_bytes"] == (output / "review-pack-v1.json").stat().st_size
    )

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
        if path.is_file()
        and path.name not in {"review-pack-v1.json", "review-pack-manifest-v1.json"}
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


def test_detached_review_pack_hash_rejects_unsealed_summary_tampering(
    tmp_path: Path,
):
    """A review task edit must fail the detached pack seal before resume."""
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
    pack["review_tasks"] = ["skip_all_review"]
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(**arguments)


@pytest.mark.parametrize("tamper", ("extra_field", "review_tasks"))
def test_resealed_pack_still_requires_exact_schema_and_review_tasks(
    tmp_path: Path, tamper: str
):
    """A locally recomputed seal cannot legitimize semantic pack tampering."""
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
    if tamper == "extra_field":
        pack["unexpected"] = "accepted-by-loose-schema"
    else:
        pack["review_tasks"] = ["skip_all_review"]
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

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


def test_pipeline_atomically_upgrades_the_same_pending_output_after_approval(
    tmp_path: Path,
):
    """An exact approval should upgrade, not collide with, its pending subject."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "output"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    evidence_receipt = json.loads(
        (output / "medical-evidence-receipt-v1.json").read_text(encoding="utf-8")
    )
    approved = _upgrade_approval(pending, output)

    result = run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": approved},
        output_dir=output,
        fps=1,
    )

    pack = json.loads(result.review_pack_path.read_text(encoding="utf-8"))
    history = json.loads(
        (output / "transition-history-v1.json").read_text(encoding="utf-8")
    )
    assert result.status == "draft_ready_for_human_review"
    assert result.draft_path == output / "render" / "draft.mp4"
    assert result.draft_path.is_file()
    assert history["transitions"][0]["from_status"] == "pending_human_review"
    assert history["transitions"][0]["to_status"] == "draft_ready_for_human_review"
    assert (
        history["transitions"][0]["review_subject_sha256"]
        == evidence_receipt["review_subject_sha256"]
    )
    assert pack["transition_history"]["path"] == "transition-history-v1.json"


def test_pending_upgrade_requires_both_external_approval_anchors(tmp_path: Path):
    """A fresh four-field receipt cannot authorize replacement of a pending pack."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "pending"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    evidence = json.loads(
        (output / "medical-evidence-receipt-v1.json").read_text(encoding="utf-8")
    )
    unanchored = _approve_authoring(pending, evidence["review_subject_sha256"])

    with pytest.raises(PipelineError, match="锚点"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": unanchored},
            output_dir=output,
            fps=1,
        )

    assert (
        json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))[
            "status"
        ]
        == "pending_human_review"
    )


def test_fresh_approved_output_rejects_pending_upgrade_anchors(tmp_path: Path):
    """An anchored receipt is valid only against the pending pack it names."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    pending_output = tmp_path / "pending"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=pending_output,
    )
    anchored = _upgrade_approval(pending, pending_output)

    with pytest.raises(PipelineError, match="锚点"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": anchored},
            output_dir=tmp_path / "fresh",
            fps=1,
        )


def test_upgrade_preserves_all_pending_canonical_bytes_and_receipt_anchors(
    tmp_path: Path,
):
    """The approved pack carries the exact canonical state reviewed by the human."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "upgraded"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    prior_bytes = {
        source_path: (output / source_path).read_bytes()
        for source_path in PRIOR_CANONICAL_PATHS
    }
    prior_pack = json.loads(
        (output / "review-pack-v1.json").read_text(encoding="utf-8")
    )
    prior_manifest = json.loads(
        (output / "review-pack-manifest-v1.json").read_text(encoding="utf-8")
    )
    approved = _upgrade_approval(pending, output)

    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": approved},
        output_dir=output,
        fps=1,
    )

    pack = json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))
    history = json.loads(
        (output / "transition-history-v1.json").read_text(encoding="utf-8")
    )
    transition = history["transitions"][0]
    artifact_paths = {item["path"] for item in pack["artifacts"]}
    for source_path, prior_path in PRIOR_CANONICAL_PATHS.items():
        assert (output / Path(prior_path)).read_bytes() == prior_bytes[source_path]
        assert prior_path in artifact_paths
    assert [item["path"] for item in transition["prior_canonical_artifacts"]] == list(
        PRIOR_CANONICAL_PATHS.values()
    )
    assert transition["prior_request_sha256"] == prior_pack["request_sha256"]
    assert (
        transition["prior_review_pack_sha256"] == prior_manifest["review_pack_sha256"]
    )
    approved_brief = json.loads(
        (output / "rewrite-brief-v1.json").read_text(encoding="utf-8")
    )
    receipt = approved_brief["evidence"][0]["medical_review_receipt"]
    assert receipt["prior_pending_request_sha256"] == prior_pack["request_sha256"]
    assert (
        receipt["prior_pending_review_pack_sha256"]
        == (prior_manifest["review_pack_sha256"])
    )


def test_failed_approval_render_leaves_the_verified_pending_pack_byte_intact(
    tmp_path: Path,
):
    """A Task 4 failure during upgrade must not damage the pending transaction."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "output"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    approved = _upgrade_approval(pending, output)
    before = {
        path.relative_to(output).as_posix(): path.read_bytes()
        for path in output.rglob("*")
        if path.is_file()
    }

    with pytest.raises(PipelineError, match="校验失败|Task 4渲染失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            style_path=tmp_path / "missing-style.json",
            fps=1,
        )

    after = {
        path.relative_to(output).as_posix(): path.read_bytes()
        for path in output.rglob("*")
        if path.is_file()
    }
    assert after == before
    assert (
        json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))[
            "status"
        ]
        == "pending_human_review"
    )


def test_stale_approval_is_rejected_in_a_fresh_output_directory(tmp_path: Path):
    """A valid-looking receipt for one subject cannot authorize changed public copy."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    first = tmp_path / "first"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=first,
    )
    receipt = json.loads(
        (first / "medical-evidence-receipt-v1.json").read_text(encoding="utf-8")
    )
    changed = _approve_authoring(pending, receipt["review_subject_sha256"])
    changed["cards"] = {
        **changed["cards"],
        "public_title": "这是一份已经改变的公开标题",
    }

    with pytest.raises(PipelineError, match="审阅主体"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": changed},
            output_dir=tmp_path / "fresh",
            fps=1,
        )


def test_stale_approval_cannot_upgrade_the_existing_pending_output(tmp_path: Path):
    """A changed subject with the old receipt leaves the pending output untouched."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "same-output"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    before = {
        path.relative_to(output).as_posix(): path.read_bytes()
        for path in output.rglob("*")
        if path.is_file()
    }
    changed = _upgrade_approval(pending, output)
    changed["cards"] = {
        **changed["cards"],
        "public_title": "变更后却复用旧审批的标题",
    }

    with pytest.raises(PipelineError, match="审阅主体"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": changed},
            output_dir=output,
            fps=1,
        )

    assert {
        path.relative_to(output).as_posix(): path.read_bytes()
        for path in output.rglob("*")
        if path.is_file()
    } == before


def test_pipeline_accepts_a_sanitized_wx_import_and_keeps_it_review_only(
    tmp_path: Path,
):
    """The supported wx route consumes only its sanitized projection."""
    export = tmp_path / "wx-export.json"
    export.write_text(
        json.dumps(
            [
                {
                    "video_id": "wx-safe-1",
                    "title": "餐后记录体重走向",
                    "duration": "00:45",
                    "like_count": 88,
                    "description": "安全抽象主题",
                    "observed_at": "2026-08-24T16:00:00+08:00",
                    "comments": [{"commenter_id": "private-id", "text": "raw"}],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = import_wx_channel_export(export)
    output = tmp_path / "wx-output"
    abstract_topic = source.catalog.topics[0].abstract_topic

    result = run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={abstract_topic: _authoring()},
        output_dir=output,
    )

    pack = json.loads(result.review_pack_path.read_text(encoding="utf-8"))
    assert result.status == "pending_human_review"
    assert pack["selected_topic"]["source_label"] == "本地 wx_channel 导出（已脱敏）"
    assert pack["automatic_publishing"] is False
    assert not list(output.rglob("*.mp4"))


def test_sanitized_wx_description_hash_cannot_bypass_originality(
    tmp_path: Path,
) -> None:
    """Dropping the source-description hash would approve an exact copied card."""
    copied_claim = "晚饭以后沿河缓慢步行十二分钟"
    raw_description = f"前置信息{copied_claim}后置信息"
    export = tmp_path / "wx-description.json"
    export.write_text(
        json.dumps(
            [
                {
                    "video_id": "wx-description-1",
                    "title": "餐后日常记录",
                    "duration": "00:45",
                    "like_count": 88,
                    "description": raw_description,
                    "observed_at": "2026-08-24T16:00:00+08:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = import_wx_channel_export(export)
    abstract_topic = source.catalog.topics[0].abstract_topic
    copied = _authoring()
    copied["cards"]["items"][0]["claim"] = copied_claim

    with pytest.raises(PipelineError, match="原创|安全主题"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={abstract_topic: copied},
            output_dir=tmp_path / "copied-output",
        )

    assert not (tmp_path / "copied-output").exists()


def test_sanitized_wx_description_12gram_blocks_public_title_and_unicode_evasion(
    tmp_path: Path,
) -> None:
    """Checking claims only or hashing pre-normalized text would leave two bypasses."""
    source_phrase = "abcdefghijkl"
    export = tmp_path / "wx-unicode-description.json"
    export.write_text(
        json.dumps(
            [
                {
                    "video_id": "wx-description-unicode",
                    "title": "餐后日常记录",
                    "duration": "00:45",
                    "like_count": 88,
                    "description": "前缀ＡＢＣＤＥＦＧＨＩＪＫＬ后缀",
                    "observed_at": "2026-08-24T16:00:00+08:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = import_wx_channel_export(export)
    abstract_topic = source.catalog.topics[0].abstract_topic
    copied = _authoring()
    copied["cards"]["public_title"] = source_phrase

    with pytest.raises(PipelineError, match="原创|安全主题"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={abstract_topic: copied},
            output_dir=tmp_path / "unicode-output",
        )


@pytest.mark.parametrize(
    "fingerprints",
    (
        ("f" * 64, "0" * 64),
        ["0" * 64],
        ("0" * 64, "0" * 64),
        (7,),
        7,
    ),
)
def test_pipeline_rejects_tampered_sanitized_fingerprint_schema(
    tmp_path: Path, fingerprints: object
) -> None:
    """Constructible objects cannot bypass exact fingerprint exchange validation."""
    export = tmp_path / "wx-tampered-schema.json"
    export.write_text(
        json.dumps(
            [
                {
                    "video_id": "wx-tampered-schema",
                    "title": "餐后日常记录",
                    "duration": "00:45",
                    "like_count": 88,
                    "description": "abcdefghijklmn",
                    "observed_at": "2026-08-24T16:00:00+08:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    source = import_wx_channel_export(export)
    record = source.records[0]
    tampered = replace(
        source,
        records=(
            replace(
                record,
                source_comparison_text_sha256s=fingerprints,  # type: ignore[arg-type]
            ),
        ),
    )

    with pytest.raises(PipelineError, match="脱敏|校验|schema"):
        run_benchmark_replica_pipeline(
            source=tampered,
            authoring_by_topic={record.abstract_topic: _authoring()},
            output_dir=tmp_path / "tampered-output",
        )


def test_safe_artifact_path_rejects_an_ancestor_symlink_or_reparse_escape(
    tmp_path: Path,
):
    """A regular file reached through a linked ancestor is outside the pack root."""
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "payload.json").write_text("{}", encoding="utf-8")
    link = root / "linked"
    if os.name == "nt":
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert created.returncode == 0, created.stderr
    else:
        link.symlink_to(outside, target_is_directory=True)
    try:
        with pytest.raises(PipelineError, match="校验失败"):
            _safe_artifact_path(root, "linked/payload.json")
    finally:
        if link.exists():
            link.rmdir()


@pytest.mark.parametrize("tamper", ("draft_path", "draft_metadata", "render_summary"))
def test_approved_pack_cross_binds_draft_and_render_summaries(
    tmp_path: Path, tamper: str
):
    """Valid Task 4 files cannot excuse a forged outer approved summary."""
    source, approved, output = _approved_output(tmp_path)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    if tamper == "draft_path":
        pack["draft"]["path"] = "render/cards/card-01.png"
    elif tamper == "draft_metadata":
        pack["draft"]["width"] = 1079
    else:
        timing = next(
            item
            for item in pack["artifacts"]
            if item["path"] == "render/timing-v1.json"
        )
        pack["render_receipt"] = {**timing}
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_task4_receipt_mismatch_is_rejected_even_after_outer_hashes_are_updated(
    tmp_path: Path,
):
    """A self-consistent outer manifest must not hide a corrupt Task 4 receipt."""
    source, approved, output = _approved_output(tmp_path)
    task4_path = output / "render" / "render-receipt-v1.json"
    task4 = json.loads(task4_path.read_text(encoding="utf-8"))
    task4["draft"]["width"] = 1079
    task4_path.write_text(json.dumps(task4, ensure_ascii=False), encoding="utf-8")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    task4_hash = _file_sha256(task4_path)
    task4_bytes = task4_path.stat().st_size
    for artifact in pack["artifacts"]:
        if artifact["path"] == "render/render-receipt-v1.json":
            artifact["sha256"] = task4_hash
            artifact["bytes"] = task4_bytes
    pack["render_receipt"]["sha256"] = task4_hash
    pack["render_receipt"]["bytes"] = task4_bytes
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败|Task 4渲染失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_valid_looking_transition_history_tampering_is_rejected(tmp_path: Path):
    """Resealing cannot detach an upgrade history from its approved subject."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    pending = _authoring()
    output = tmp_path / "upgraded"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": pending},
        output_dir=output,
    )
    approved = _upgrade_approval(pending, output)
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": approved},
        output_dir=output,
        fps=1,
    )
    history_path = output / "transition-history-v1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    history["transitions"][0]["review_subject_sha256"] = "0" * 64
    history_path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    history_hash = _file_sha256(history_path)
    history_bytes = history_path.stat().st_size
    for artifact in pack["artifacts"]:
        if artifact["path"] == "transition-history-v1.json":
            artifact["sha256"] = history_hash
            artifact["bytes"] = history_bytes
    pack["transition_history"]["sha256"] = history_hash
    pack["transition_history"]["bytes"] = history_bytes
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


@pytest.mark.parametrize(
    "summary_key",
    (
        "selected_topic",
        "originality_receipt",
        "medical_evidence_receipt",
    ),
)
def test_resealed_extra_approval_like_field_in_pending_summary_is_rejected(
    tmp_path: Path, summary_key: str
):
    """Nested summaries are closed schemas, not extension points for approval."""
    source = _catalog(tmp_path, [_topic("安全主题", "安全抽象主题", 10)])
    authoring = _authoring()
    output = tmp_path / "pending"
    run_benchmark_replica_pipeline(
        source=source,
        authoring_by_topic={"安全抽象主题": authoring},
        output_dir=output,
    )
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack[summary_key]["human_approved"] = True
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": authoring},
            output_dir=output,
        )


@pytest.mark.parametrize("summary_key", ("draft", "render_receipt"))
def test_resealed_extra_field_in_fresh_approved_summary_is_rejected(
    tmp_path: Path, summary_key: str
):
    """Fresh-approved render summaries also use exact nested schemas."""
    source, approved, output = _approved_output(tmp_path)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack[summary_key]["human_approved"] = True
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_resealed_extra_field_in_upgrade_transition_summary_is_rejected(
    tmp_path: Path,
):
    """Upgrade history summaries reject approval-like extension fields."""
    source, approved, output = _upgraded_output(tmp_path)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["transition_history"]["human_approved"] = True
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_transition_count_rejects_boolean_integer_alias(tmp_path: Path):
    """Python's bool/int equality cannot bypass the exact summary type contract."""
    source, approved, output = _upgraded_output(tmp_path)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["transition_history"]["transition_count"] = True
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_resealed_upgrade_cannot_delete_history_and_prior_state_rows(tmp_path: Path):
    """An upgraded output cannot be relabelled as a history-free fresh approval."""
    source, approved, output = _upgraded_output(tmp_path)
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    removed_paths = {
        item["path"]
        for item in pack["artifacts"]
        if item["path"] == "transition-history-v1.json"
        or item["path"].startswith("prior-state/")
    }
    assert removed_paths == {
        "transition-history-v1.json",
        "prior-state/review-pack-v1.json",
        "prior-state/review-pack-manifest-v1.json",
        *PRIOR_CANONICAL_PATHS.values(),
    }
    for relative in removed_paths:
        (output / Path(relative)).unlink()
    pack["artifacts"] = [
        item for item in pack["artifacts"] if item["path"] not in removed_paths
    ]
    pack["transition_history"] = None
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_fresh_approved_output_rejects_prior_state_without_transition(tmp_path: Path):
    """Fresh approval is an exact distinct state, not a partial upgrade state."""
    source, approved, output = _approved_output(tmp_path)
    prior = output / "prior-state" / "review-pack-v1.json"
    prior.parent.mkdir()
    prior.write_text("{}", encoding="utf-8")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["artifacts"].append(
        {
            "path": "prior-state/review-pack-v1.json",
            "sha256": _file_sha256(prior),
            "bytes": prior.stat().st_size,
        }
    )
    pack["artifacts"].sort(key=lambda item: item["path"])
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


def test_resealed_arbitrary_prior_hashes_are_rejected_against_preserved_bytes(
    tmp_path: Path,
):
    """Syntactically valid hashes cannot replace the measured pending state."""
    source, approved, output = _upgraded_output(tmp_path)
    history_path = output / "transition-history-v1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    history["transitions"][0]["prior_request_sha256"] = "a" * 64
    history["transitions"][0]["prior_review_pack_sha256"] = "b" * 64
    history_path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    _update_artifact_binding(pack, output, "transition-history-v1.json")
    history_artifact = next(
        item
        for item in pack["artifacts"]
        if item["path"] == "transition-history-v1.json"
    )
    pack["transition_history"] = {
        **history_artifact,
        "transition_count": 1,
    }
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


@pytest.mark.parametrize("prior_path", tuple(PRIOR_CANONICAL_PATHS.values()))
def test_resealed_upgrade_rejects_each_missing_prior_canonical_artifact(
    tmp_path: Path, prior_path: str
):
    """Every canonical document reviewed in pending state is mandatory history."""
    source, approved, output = _upgraded_output(tmp_path)
    target = output / Path(prior_path)
    assert target.is_file()
    target.unlink()
    history_path = output / "transition-history-v1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    history["transitions"][0]["prior_canonical_artifacts"] = [
        item
        for item in history["transitions"][0]["prior_canonical_artifacts"]
        if item["path"] != prior_path
    ]
    history_path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["artifacts"] = [
        item for item in pack["artifacts"] if item["path"] != prior_path
    ]
    _rebind_transition_history(pack, output)
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


@pytest.mark.parametrize("prior_path", tuple(PRIOR_CANONICAL_PATHS.values()))
def test_resealed_upgrade_rejects_each_tampered_prior_canonical_artifact(
    tmp_path: Path, prior_path: str
):
    """Resealing current rows cannot detach old canonical bytes from the prior pack."""
    source, approved, output = _upgraded_output(tmp_path)
    target = output / Path(prior_path)
    assert target.is_file()
    target.write_bytes(target.read_bytes() + b" \n")
    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    _update_artifact_binding(pack, output, prior_path)
    artifact = next(item for item in pack["artifacts"] if item["path"] == prior_path)
    history_path = output / "transition-history-v1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    prior_rows = history["transitions"][0]["prior_canonical_artifacts"]
    prior_rows[
        prior_rows.index(
            next(item for item in prior_rows if item["path"] == prior_path)
        )
    ] = {**artifact}
    history_path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    _rebind_transition_history(pack, output)
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )


@pytest.mark.parametrize("target", ("pack", "request", "nested_summary", "manifest"))
def test_resealed_tampered_preserved_prior_bundle_is_rejected(
    tmp_path: Path, target: str
):
    """The preserved pending pack and its original detached seal stay immutable."""
    source, approved, output = _upgraded_output(tmp_path)
    prior_pack_path = output / "prior-state" / "review-pack-v1.json"
    prior_manifest_path = output / "prior-state" / "review-pack-manifest-v1.json"
    assert prior_pack_path.is_file() and prior_manifest_path.is_file()
    if target in {"pack", "request", "nested_summary"}:
        prior_pack = json.loads(prior_pack_path.read_text(encoding="utf-8"))
        if target == "pack":
            prior_pack["public_title"] = "被改写的历史标题"
        elif target == "request":
            prior_pack["request_sha256"] = "a" * 64
        else:
            prior_pack["originality_receipt"]["path"] = (
                "medical-evidence-receipt-v1.json"
            )
        prior_pack_path.write_text(
            json.dumps(prior_pack, ensure_ascii=False), encoding="utf-8"
        )
        prior_manifest = json.loads(prior_manifest_path.read_text(encoding="utf-8"))
        prior_manifest["review_pack_sha256"] = _file_sha256(prior_pack_path)
        prior_manifest["review_pack_bytes"] = prior_pack_path.stat().st_size
        prior_manifest_path.write_text(
            json.dumps(prior_manifest, ensure_ascii=False), encoding="utf-8"
        )
    else:
        prior_manifest = json.loads(prior_manifest_path.read_text(encoding="utf-8"))
        prior_manifest["human_approved"] = True
        prior_manifest_path.write_text(
            json.dumps(prior_manifest, ensure_ascii=False), encoding="utf-8"
        )

    history_path = output / "transition-history-v1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    transition = history["transitions"][0]
    if target == "request":
        transition["prior_request_sha256"] = "a" * 64
    transition["prior_review_pack_sha256"] = _file_sha256(prior_pack_path)
    transition["prior_review_pack_bytes"] = prior_pack_path.stat().st_size
    transition["prior_review_pack_manifest_sha256"] = _file_sha256(prior_manifest_path)
    transition["prior_review_pack_manifest_bytes"] = prior_manifest_path.stat().st_size
    history_path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")

    pack_path = output / "review-pack-v1.json"
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    for relative in (
        "prior-state/review-pack-v1.json",
        "prior-state/review-pack-manifest-v1.json",
        "transition-history-v1.json",
    ):
        _update_artifact_binding(pack, output, relative)
    history_artifact = next(
        item
        for item in pack["artifacts"]
        if item["path"] == "transition-history-v1.json"
    )
    pack["transition_history"] = {**history_artifact, "transition_count": 1}
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    _reseal_pack(output)

    with pytest.raises(PipelineError, match="校验失败"):
        run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic={"安全抽象主题": approved},
            output_dir=output,
            fps=1,
        )
