from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from app.services import health_content


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "scripts"
    / "prepare_benchmark_five_topic_batch.py"
)
CATALOG = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)
BATCH = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "data"
    / "02_对标原创减脂批次"
    / "batch-01"
    / "active-batch.json"
)
EXPECTED_SOURCE_IDS = [
    "topic-56de7e1e8ab06cdef40ac4ac",
    "topic-seed-13",
    "topic-da287ea36721c4f8e9ac96b5",
    "topic-3e5470dd91271bda7b419577",
    "topic-afe9fe694f274217c72dd436",
]


def _run(output: Path, *, catalog: Path = CATALOG) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--catalog",
            str(catalog),
            "--batch",
            str(BATCH),
            "--output",
            str(output),
        ],
        cwd=PROJECT_ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONUTF8": "1"},
    )


def test_prepare_batch_writes_five_medical_review_items_with_real_bindings(
    tmp_path: Path,
) -> None:
    """Catches missing topics, copied scripts, and a medical gate marked approved."""
    output = tmp_path / "review-pack"

    completed = _run(output)

    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result == {
        "status": "medical_review_pending",
        "batch_id": "HB20260829",
        "item_count": 5,
        "output": str(output.resolve()),
        "next_action": "由胡秋生对同一交接包中的5条原创稿与医学边界逐条审核",
    }
    assert {item.name for item in output.iterdir()} == {
        "artifact-receipts-v1.json",
        "medical-review-handoff-v1.json",
        "medical-review-handoff.md",
        "topics",
    }
    handoff = json.loads(
        (output / "medical-review-handoff-v1.json").read_text(encoding="utf-8")
    )
    assert handoff["schema"] == "benchmark-five-topic-medical-review-handoff-v1"
    assert handoff["status"] == "medical_review_pending"
    assert handoff["reviewer_requested"] == "胡秋生"
    assert handoff["approval_record_present"] is False
    assert handoff["distribution_capability_absent"] is True
    assert [item["source_topic_id"] for item in handoff["items"]] == (
        EXPECTED_SOURCE_IDS
    )
    assert len(handoff["items"]) == 5

    batch = json.loads(BATCH.read_text(encoding="utf-8"))
    for index, handoff_item in enumerate(handoff["items"], start=1):
        content_id = f"HC20260829-{index:03d}"
        topic_root = output / "topics" / content_id
        assert {item.name for item in topic_root.iterdir()} == {
            "evidence-v01.json",
            "manifest-v01.json",
            "narration-script-v01.txt",
            "storyboard-outline-v01.json",
        }
        manifest = json.loads(
            (topic_root / "manifest-v01.json").read_text(encoding="utf-8")
        )
        validated = health_content.validate_manifest(manifest)
        assert validated["content_id"] == content_id
        assert validated["batch_id"] == "HB20260829"
        assert validated["topic"] == batch["topics"][index - 1]["topic"]
        assert validated["medical_review"] == {
            "status": "pending",
            "reviewer": "",
            "reviewed_at": "",
            "notes": "等待真实医学人工审核；不得将批次范围确认视为医学批准。",
        }
        script = (topic_root / "narration-script-v01.txt").read_text(
            encoding="utf-8"
        ).strip()
        assert 135 <= len(script) <= 220
        assert handoff_item["source_raw_title"] not in script
        assert "医疗专业人员" in script or "专业建议" in script
        storyboard = json.loads(
            (topic_root / "storyboard-outline-v01.json").read_text(encoding="utf-8")
        )
        assert storyboard["format"] == "1080x1920"
        assert storyboard["style"] == "2.5D生活场景+程序化数据互动"
        assert 6 <= len(storyboard["cards"]) <= 10

    receipts = json.loads(
        (output / "artifact-receipts-v1.json").read_text(encoding="utf-8")
    )
    for artifact in receipts["artifacts"]:
        path = output / artifact["path"]
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact["sha256"]
        assert path.stat().st_size == artifact["bytes"]

    protein_manifest = json.loads(
        (
            output
            / "topics"
            / "HC20260829-004"
            / "manifest-v01.json"
        ).read_text(encoding="utf-8")
    )
    myplate = next(
        source
        for source in protein_manifest["sources"]
        if source["title"] == "Protein Foods"
    )
    assert myplate["published_at"] == "未标注"
    assert myplate["accessed_at"] == "2026-08-29"


def test_prepare_batch_rejects_changed_benchmark_source(tmp_path: Path) -> None:
    """Catches a catalog title replacement under an approved source topic id."""
    changed_catalog = tmp_path / "changed-catalog.json"
    payload = json.loads(CATALOG.read_text(encoding="utf-8"))
    target = next(
        item
        for item in payload["topics"]
        if item["source_topic_id"] == EXPECTED_SOURCE_IDS[0]
    )
    target["raw_title"] = "被替换的题面"
    changed_catalog.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    output = tmp_path / "review-pack"

    completed = _run(output, catalog=changed_catalog)

    assert completed.returncode == 3
    assert json.loads(completed.stdout)["status"] == "invalid"
    assert "目标选题证据已变更" in completed.stdout
    assert not output.exists()


def test_prepare_batch_refuses_to_overwrite_review_pack(tmp_path: Path) -> None:
    """Catches a rerun that would silently replace a reviewed artifact."""
    output = tmp_path / "review-pack"
    first = _run(output)
    before = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }

    repeated = _run(output)

    assert first.returncode == 0
    assert repeated.returncode == 3
    assert "已存在" in repeated.stdout
    after = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }
    assert after == before
