from __future__ import annotations

import importlib
import importlib.util
import hashlib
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
DELIVERY_ROOT = PACKAGE_ROOT / "blind-delivery"


def test_review_packet_binds_all_three_anonymous_entries_to_current_assets() -> None:
    """The human scorecard must name every playback item without model identity."""
    assert importlib.util.find_spec("app.services.qwen3_round2_review") is not None
    validate_blind_review_packet = importlib.import_module(
        "app.services.qwen3_round2_review"
    ).validate_blind_review_packet
    receipt = validate_blind_review_packet(PACKAGE_ROOT, project_root=PROJECT_ROOT)

    assert receipt["blind_labels"] == ["试听-01", "试听-02", "试听-03"]
    assert receipt["candidate_count"] == 3
    assert receipt["wav_media_checks"] == [
        {"blind_label": "试听-01", "duration_seconds": 19.68, "loudness_lufs": -19.0, "true_peak_dbtp": -2.12},
        {"blind_label": "试听-02", "duration_seconds": 18.48, "loudness_lufs": -19.18, "true_peak_dbtp": -2.0},
        {"blind_label": "试听-03", "duration_seconds": 20.72, "loudness_lufs": -19.04, "true_peak_dbtp": -2.0},
    ]
    assert receipt["delivery_mp3_media_checks"] == [
        {"blind_label": "试听-01", "duration_seconds": 19.68, "loudness_lufs": -19.27, "true_peak_dbtp": -2.39},
        {"blind_label": "试听-02", "duration_seconds": 18.48, "loudness_lufs": -19.44, "true_peak_dbtp": -2.25},
        {"blind_label": "试听-03", "duration_seconds": 20.72, "loudness_lufs": -19.3, "true_peak_dbtp": -2.26},
    ]


def test_blind_delivery_contains_only_anonymous_reviewer_files() -> None:
    """The reviewer bundle must not expose source candidate names or internal receipts."""
    assert DELIVERY_ROOT.is_dir()
    assert {path.name for path in DELIVERY_ROOT.iterdir()} == {
        "AI-披露.txt",
        "blind-playback-order-v1.m3u",
        "blind-scorecard-v1.md",
        "hashes-v1.json",
        "试听-01.mp3",
        "试听-02.mp3",
        "试听-03.mp3",
    }
    playlist = (DELIVERY_ROOT / "blind-playback-order-v1.m3u").read_text(encoding="utf-8")
    assert [line for line in playlist.splitlines() if line and not line.startswith("#")] == [
        "试听-01.mp3",
        "试听-02.mp3",
        "试听-03.mp3",
    ]
    for public_file in DELIVERY_ROOT.iterdir():
        assert "candidate-" not in public_file.name.casefold()
        if public_file.suffix != ".mp3":
            assert "candidate-" not in public_file.read_text(encoding="utf-8").casefold()


def test_review_packet_rejects_a_manifest_declared_as_reviewer_visible(tmp_path: Path) -> None:
    """A reviewer-visible manifest would reveal engine/model information before scoring."""
    module = importlib.import_module("app.services.qwen3_round2_review")
    package = tmp_path / "qwen3-round2"
    shutil.copytree(PACKAGE_ROOT, package)
    receipt_path = package / "blind-review-receipt-v1.json"
    (package / "blind-delivery" / "manifest-v1.json").write_text(
        receipt_path.read_text(encoding="utf-8"), encoding="utf-8"
    )

    with pytest.raises(module.Qwen3Round2ReviewError, match="allowlist"):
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


def test_review_packet_rejects_delivery_mp3s_outside_the_loudness_spread_limit(
    tmp_path: Path,
) -> None:
    """The reviewer-facing MP3s, not only the source WAVs, must remain comparable."""
    module = importlib.import_module("app.services.qwen3_round2_review")
    package = tmp_path / "qwen3-round2"
    shutil.copytree(PACKAGE_ROOT, package)
    boosted = tmp_path / "boosted.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(package / "candidate-b.mp3"),
            "-af",
            "volume=6dB",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-b:a",
            "192k",
            str(boosted),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    shutil.copyfile(boosted, package / "candidate-b.mp3")
    shutil.copyfile(boosted, package / "blind-delivery" / "试听-01.mp3")
    updated_hash = hashlib.sha256(boosted.read_bytes()).hexdigest()
    manifest_path = package / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["candidates"][1]["mp3_sha256"] = updated_hash
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    receipt_path = package / "blind-review-receipt-v1.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["playbacks"][0]["mp3_sha256"] = updated_hash
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
    hashes_path = package / "blind-delivery" / "hashes-v1.json"
    hashes = json.loads(hashes_path.read_text(encoding="utf-8"))
    hashes["playbacks"][0]["mp3_sha256"] = updated_hash
    hashes_path.write_text(json.dumps(hashes, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(module.Qwen3Round2ReviewError, match="MP3 loudness spread"):
        module.validate_blind_review_packet(package, project_root=PROJECT_ROOT)


def test_review_verification_script_prints_the_blind_receipt() -> None:
    """Operators need one read-only command that verifies the public review package."""
    script = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "verify_qwen3_round2_blind_review.py"
    completed = subprocess.run(
        [sys.executable, str(script)], cwd=PROJECT_ROOT, check=False, capture_output=True, text=True
    )

    assert completed.returncode == 0, completed.stderr
    receipt = json.loads(completed.stdout)
    assert receipt["blind_labels"] == ["试听-01", "试听-02", "试听-03"]
    assert receipt["candidate_count"] == 3
    assert len(receipt["delivery_mp3_media_checks"]) == 3
