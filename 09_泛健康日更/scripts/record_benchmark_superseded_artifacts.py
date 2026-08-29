#!/usr/bin/env python3
"""可恢复地归档已被安全/字幕加固版取代的未终审草稿，并重建哈希清单。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from uuid import uuid4


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_five_topic_production import (  # noqa: E402
    EXPECTED_CONTENT_IDS,
    safe_package_artifact,
    sha256_file,
)


PRODUCTION_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "batch-007-five-topic-production-v01"
)
SUPERSEDED_ROOT = PRODUCTION_ROOT / ".superseded"
MANIFEST_NAME = "superseded-review-manifest-v1.json"


def record_superseded_artifacts() -> dict[str, object]:
    production = PRODUCTION_ROOT.resolve(strict=True)
    SUPERSEDED_ROOT.mkdir(exist_ok=True)
    if SUPERSEDED_ROOT.is_symlink() or SUPERSEDED_ROOT.resolve(strict=True).parent != production:
        raise ValueError("已替代草稿目录不安全")
    for content_id in EXPECTED_CONTENT_IDS:
        source = PRODUCTION_ROOT / "topics" / content_id / "video-v01"
        destination = SUPERSEDED_ROOT / f"{content_id}-video-v01-before-caption-hardening"
        if source.exists():
            if (
                source.is_symlink()
                or source.resolve(strict=True).parent
                != (PRODUCTION_ROOT / "topics" / content_id).resolve(strict=True)
                or destination.exists()
            ):
                raise ValueError(f"{content_id}已替代视频归档目标不安全")
            os.replace(source, destination)
        elif not destination.is_dir() or destination.is_symlink():
            raise ValueError(f"{content_id}缺少可归档的 video-v01")

    moved_asr = False
    for content_id in EXPECTED_CONTENT_IDS:
        source = PRODUCTION_ROOT / "topics" / content_id / "asr-v01"
        destination = SUPERSEDED_ROOT / f"{content_id}-asr-v01-before-segment-binding"
        if source.exists():
            if source.is_symlink() or destination.exists():
                raise ValueError(f"{content_id}已替代ASR归档目标不安全")
            os.replace(source, destination)
            moved_asr = True
        elif not destination.is_dir() or destination.is_symlink():
            raise ValueError(f"{content_id}缺少可归档的 asr-v01")

    if moved_asr:
        source = PRODUCTION_ROOT / "final-review-v01"
        destination = SUPERSEDED_ROOT / "final-review-v01-before-asr-segment-binding"
        if not source.is_dir() or source.is_symlink() or destination.exists():
            raise ValueError("ASR加固前终审包归档目标不安全")
        os.replace(source, destination)

    moved_video_v02 = False
    for content_id in EXPECTED_CONTENT_IDS:
        source = PRODUCTION_ROOT / "topics" / content_id / "video-v02"
        destination = SUPERSEDED_ROOT / f"{content_id}-video-v02-before-chart-label-hardening"
        if source.exists():
            if source.is_symlink() or destination.exists():
                raise ValueError(f"{content_id}已替代video-v02归档目标不安全")
            os.replace(source, destination)
            moved_video_v02 = True
        elif not destination.is_dir() or destination.is_symlink():
            raise ValueError(f"{content_id}缺少可归档的 video-v02")

    if moved_video_v02:
        source = PRODUCTION_ROOT / "final-review-v01"
        destination = SUPERSEDED_ROOT / "final-review-v01-before-chart-label-hardening"
        if not source.is_dir() or source.is_symlink() or destination.exists():
            raise ValueError("图表标签加固前终审包归档目标不安全")
        os.replace(source, destination)

    artifacts: list[dict[str, object]] = []
    for candidate in sorted(SUPERSEDED_ROOT.rglob("*")):
        if not candidate.is_file() or candidate.name == MANIFEST_NAME:
            continue
        relative = candidate.relative_to(SUPERSEDED_ROOT).as_posix()
        safe = safe_package_artifact(SUPERSEDED_ROOT, relative)
        artifacts.append(
            {
                "path": relative,
                "sha256": sha256_file(safe),
                "bytes": safe.stat().st_size,
            }
        )
    manifest = {
        "schema": "benchmark-five-topic-superseded-review-manifest-v1",
        "status": "superseded_not_for_review_or_publish",
        "reason": "replaced_before_human_final_review_after_security_caption_asr_and_chart_hardening",
        "artifacts": artifacts,
        "distribution_capability_absent": True,
    }
    destination = SUPERSEDED_ROOT / MANIFEST_NAME
    temporary = SUPERSEDED_ROOT / f".{MANIFEST_NAME}.{uuid4().hex}.tmp"
    try:
        temporary.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "status": manifest["status"],
        "artifact_count": len(artifacts),
        "manifest_sha256": sha256_file(destination),
    }


if __name__ == "__main__":
    print(json.dumps(record_superseded_artifacts(), ensure_ascii=False))
