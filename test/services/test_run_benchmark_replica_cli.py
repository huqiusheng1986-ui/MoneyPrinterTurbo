from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from app.services.benchmark_rewrite import (
    build_rewrite_brief,
    compute_review_subject_sha256,
)
from app.services.benchmark_topic_catalog import BenchmarkTopic


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "run_benchmark_replica.py"
SUPPORT = "连续数日形成的变化走向通常比单次读数更有解释力。"


def _write_catalog(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "schema": "benchmark-topic-catalog-v1",
                "topics": [
                    {
                        "title": "体重突然上涨是否等于长胖",
                        "duration": "00:35",
                        "public_metric": 10,
                        "abstract_topic": "短期体重上涨不等于脂肪增加",
                        "source_label": "公开账号页可见条目",
                        "observed_at": "2026-08-24T08:00:00+08:00",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _content_payload(*, approved: bool) -> dict[str, object]:
    snapshot = f"日常体重会出现短时起伏。{SUPPORT}"
    claims = [
        "先固定每天记录体重的时间。",
        "一次读数只代表当下的总重量。",
        "短时起伏可能来自身体水分变化。",
        "胃肠内容物也会改变秤上读数。",
        "连续记录更适合观察个人走向。",
        "异常的大幅变化需要专业人员评估。",
    ]
    payload = {
        "schema": "benchmark-replica-authoring-v1",
        "topics": [
            {
                "abstract_topic": "短期体重上涨不等于脂肪增加",
                "benchmark_texts": ["体重突然上涨是否等于长胖"],
                "evidence": [
                    {
                        "title": "Synthetic evidence fixture",
                        "publisher": "World Health Organization",
                        "url": "https://www.who.int/news-room/fact-sheets/detail/healthy-diet",
                        "published_at": "2024-01-01",
                        "source_snapshot": snapshot,
                        "source_snapshot_hash": hashlib.sha256(
                            snapshot.encode("utf-8")
                        ).hexdigest(),
                        "verification_status": "verified",
                        "checked_by": "codex-evidence-precheck",
                        "checked_at": "2026-08-24T00:00:00+00:00",
                        "supporting_passages": [SUPPORT],
                        "human_medical_review_required": True,
                        "medical_review_status": "pending",
                        "medical_review_receipt": None,
                        "source_kind": "independent_authority",
                    }
                ],
                "cards": {
                    "public_title": "先看连续变化再理解秤上数字",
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
            }
        ],
    }
    if approved:
        authoring = payload["topics"][0]
        topic = BenchmarkTopic(
            title="体重突然上涨是否等于长胖",
            duration="00:35",
            duration_seconds=35,
            public_metric=10,
            abstract_topic="短期体重上涨不等于脂肪增加",
            source_label="公开账号页可见条目",
            observed_at=datetime.fromisoformat("2026-08-24T08:00:00+08:00"),
            risk_flags=(),
        )
        pending = build_rewrite_brief(topic, authoring["evidence"], authoring["cards"])
        authoring["evidence"][0]["medical_review_status"] = "approved"
        authoring["evidence"][0]["medical_review_receipt"] = {
            "receipt_id": "SYNTHETIC-TEST-ONLY",
            "reviewer": "synthetic-human-review-fixture",
            "reviewed_at": "2026-08-24T01:00:00+00:00",
            "review_subject_sha256": compute_review_subject_sha256(pending),
        }
    return payload


def _write_content(path: Path, *, approved: bool) -> Path:
    path.write_text(
        json.dumps(_content_payload(approved=approved), ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _run_cli(*arguments: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *(str(argument) for argument in arguments)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_cli_pending_evidence_builds_review_pack_without_mp4(tmp_path: Path):
    """Production-shaped pending evidence must stop before Task 4 rendering."""
    catalog = _write_catalog(tmp_path / "catalog.json")
    content = _write_content(tmp_path / "content.json", approved=False)
    output = tmp_path / "sample"

    completed = _run_cli(
        "--catalog",
        catalog,
        "--content",
        content,
        "--output",
        output,
    )

    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout)
    pack = json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))
    assert response["status"] == "pending_human_review"
    assert pack["status"] == "pending_human_review"
    assert pack["automatic_publishing"] is False
    assert not list(output.rglob("*.mp4"))


def test_cli_synthetic_approved_fixture_renders_via_task4_and_is_idempotent(
    tmp_path: Path,
):
    """A clearly synthetic approval must exercise the real Task 4 MP4 render path."""
    catalog = _write_catalog(tmp_path / "catalog.json")
    content = _write_content(tmp_path / "content.json", approved=True)
    output = tmp_path / "sample"
    arguments = (
        "--catalog",
        catalog,
        "--content",
        content,
        "--output",
        output,
        "--fps",
        1,
    )

    completed = _run_cli(*arguments)

    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout)
    pack = json.loads((output / "review-pack-v1.json").read_text(encoding="utf-8"))
    draft = output / pack["draft"]["path"]
    task4_receipt = output / pack["render_receipt"]["path"]
    receipt = json.loads(task4_receipt.read_text(encoding="utf-8"))
    assert response["status"] == "draft_ready_for_human_review"
    assert draft.is_file() and draft.stat().st_size > 0
    assert receipt["status"] == "render_complete"
    assert receipt["draft"]["sha256"] == hashlib.sha256(draft.read_bytes()).hexdigest()
    assert pack["automatic_publishing"] is False

    repeated = _run_cli(*arguments)
    assert repeated.returncode == 0, repeated.stderr
    assert (
        json.loads(repeated.stdout)["status"] == "already_draft_ready_for_human_review"
    )


def test_cli_rejects_two_topic_sources_instead_of_guessing(tmp_path: Path):
    """Supplying both source modes must fail closed rather than choose implicitly."""
    catalog = _write_catalog(tmp_path / "catalog.json")
    content = _write_content(tmp_path / "content.json", approved=False)
    export = tmp_path / "wx.json"
    export.write_text("[]", encoding="utf-8")

    completed = _run_cli(
        "--catalog",
        catalog,
        "--wx-import",
        export,
        "--content",
        content,
        "--output",
        tmp_path / "sample",
    )

    assert completed.returncode != 0
    assert not (tmp_path / "sample").exists()


def test_default_pending_sample_uses_corrected_evidence_bindings(tmp_path: Path):
    """Digestion maps to Cleveland and no overgeneralized glycogen claim remains."""
    output = tmp_path / "default-sample"

    completed = _run_cli("--output", output)

    assert completed.returncode == 0, completed.stderr
    brief = json.loads((output / "rewrite-brief-v1.json").read_text(encoding="utf-8"))
    evidence = brief["evidence"]
    cards = brief["items"]
    digestion = next(item for item in cards if "消化" in item["claim"])
    water = next(item for item in cards if "身体总水分" in item["claim"])

    assert len(cards) == 6
    assert not any("糖原" in item["claim"] for item in cards)
    assert digestion["evidence_index"] == 0
    assert evidence[digestion["evidence_index"]]["url"] == (
        "https://health.clevelandclinic.org/weight-fluctuations"
    )
    assert water["evidence_index"] == 1
    assert evidence[water["evidence_index"]]["url"] == (
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC5506524/"
    )
    assert all(item["medical_review_status"] == "pending" for item in evidence)
    assert not list(output.rglob("*.mp4"))
