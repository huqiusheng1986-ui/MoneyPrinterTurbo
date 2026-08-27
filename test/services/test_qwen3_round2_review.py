from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "voice-auditions"
    / "qwen3-round2"
)


def test_review_packet_binds_all_three_anonymous_entries_to_current_assets() -> None:
    """The human scorecard must name every playback item without model identity."""
    assert importlib.util.find_spec("app.services.qwen3_round2_review") is not None
    validate_blind_review_packet = importlib.import_module(
        "app.services.qwen3_round2_review"
    ).validate_blind_review_packet
    receipt = validate_blind_review_packet(PACKAGE_ROOT, project_root=PROJECT_ROOT)

    assert receipt["blind_labels"] == ["试听 01", "试听 02", "试听 03"]
    assert receipt["candidate_count"] == 3
    assert receipt.get("machine_media_checks") == [
        {"blind_label": "试听 01", "duration_seconds": 19.68, "loudness_lufs": -19.0, "true_peak_dbtp": -2.12},
        {"blind_label": "试听 02", "duration_seconds": 18.48, "loudness_lufs": -19.18, "true_peak_dbtp": -2.0},
        {"blind_label": "试听 03", "duration_seconds": 20.72, "loudness_lufs": -19.04, "true_peak_dbtp": -2.0},
    ]


def test_review_packet_rejects_a_manifest_declared_as_reviewer_visible(tmp_path: Path) -> None:
    """A reviewer-visible manifest would reveal engine/model information before scoring."""
    module = importlib.import_module("app.services.qwen3_round2_review")
    package = tmp_path / "qwen3-round2"
    shutil.copytree(PACKAGE_ROOT, package)
    receipt_path = package / "blind-review-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["anonymous_method"]["public_files"].append("manifest-v1.json")
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(module.Qwen3Round2ReviewError, match="reviewer-visible"):
        module.validate_blind_review_packet(package, project_root=PROJECT_ROOT)


def test_review_packet_rejects_a_loudness_receipt_that_disagrees_with_the_wav(
    tmp_path: Path,
) -> None:
    """The review must independently measure the WAV instead of trusting its receipt."""
    module = importlib.import_module("app.services.qwen3_round2_review")
    package = tmp_path / "qwen3-round2"
    shutil.copytree(PACKAGE_ROOT, package)
    manifest_path = package / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["candidates"][0]["normalization"]["measured_integrated_loudness_lufs"] = -18.0
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(module.Qwen3Round2ReviewError, match="loudness"):
        module.validate_blind_review_packet(package, project_root=PROJECT_ROOT)


def test_review_verification_script_prints_the_blind_receipt() -> None:
    """Operators need one read-only command that verifies the public review package."""
    script = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "verify_qwen3_round2_blind_review.py"
    completed = subprocess.run(
        [sys.executable, str(script)], cwd=PROJECT_ROOT, check=False, capture_output=True, text=True
    )

    assert completed.returncode == 0, completed.stderr
    receipt = json.loads(completed.stdout)
    assert receipt["blind_labels"] == ["试听 01", "试听 02", "试听 03"]
    assert receipt["candidate_count"] == 3
    assert len(receipt["machine_media_checks"]) == 3
