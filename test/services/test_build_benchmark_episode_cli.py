from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import wave

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "build_benchmark_episode.py"
SUPPORTING_PASSAGE = "在相近条件下连续记录，有助于观察个人变化趋势。"


def _brief_payload(*, card_count: int = 6, duration: int = 50) -> dict[str, object]:
    snapshot = f"成年人日常记录可采用固定条件。{SUPPORTING_PASSAGE}"
    claims = [
        "起床后在相近条件下记录一次。",
        "把当天的睡眠时长一并记下。",
        "留意前一天的饮食时间是否不同。",
        "观察当天活动量有没有明显变化。",
        "用同一种方式连续记录七天。",
        "再比较这一周记录里的变化范围。",
        "把记录时间固定在每天同一时段。",
        "将特殊作息单独标记在记录旁边。",
        "先观察连续数据再描述个人趋势。",
        "需要判断时带上完整记录咨询专业人员。",
    ]
    return {
        "schema": "benchmark-rewrite-brief-render-input-v1",
        "topic": {
            "title": "短期体重变化的观察角度",
            "duration": f"00:{duration:02d}",
            "duration_seconds": duration,
            "public_metric": 128000,
            "abstract_topic": "日常记录与趋势观察",
            "source_label": "公开账号页可见条目",
            "observed_at": "2026-08-24T00:00:00+00:00",
            "risk_flags": [],
        },
        "public_title": "体重变化，先看一周趋势",
        "target_duration_seconds": duration,
        "evidence": [
            {
                "title": "成年人日常记录建议",
                "publisher": "公共卫生资料库",
                "url": "https://www.who.int/publications/daily-recording",
                "published_at": "2026-08-01",
                "source_snapshot": snapshot,
                "source_snapshot_hash": hashlib.sha256(
                    snapshot.encode("utf-8")
                ).hexdigest(),
                "verification_status": "verified",
                "checked_by": "reviewer-001",
                "checked_at": "2026-08-20T08:00:00+00:00",
                "supporting_passages": [SUPPORTING_PASSAGE],
                "human_medical_review_required": True,
                "medical_review_status": "approved",
                "medical_review_receipt": {
                    "receipt_id": "medical-review-001",
                    "reviewer": "licensed-reviewer-001",
                    "reviewed_at": "2026-08-21T08:00:00+00:00",
                },
                "source_kind": "independent_authority",
            }
        ],
        "items": [
            {
                "claim": claim,
                "evidence_index": 0,
                "supporting_passage": SUPPORTING_PASSAGE,
            }
            for claim in claims[:card_count]
        ],
    }


def _write_silent_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 2000)


def _write_audio_receipt(
    path: Path,
    audio_path: Path,
    *,
    kind: str,
    expected_sha256: str | None = None,
) -> Path:
    path.write_text(
        json.dumps(
            {
                "schema": "approved-audio-asset-v1",
                "asset_kind": kind,
                "expected_sha256": expected_sha256
                or hashlib.sha256(audio_path.read_bytes()).hexdigest(),
                "rights_basis": "original_creation"
                if kind == "voice"
                else "licensed_library",
                "provenance_id": f"provenance-{kind}-001",
                "benchmark_source": False,
                "allowed_purpose": "health-card-episode-render",
                "approval_status": "approved",
                "approved_by": "asset-reviewer-001",
            },
            ensure_ascii=False,
        ),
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


def test_cli_dry_run_writes_ordered_cards_timing_and_voice_only_receipt(tmp_path: Path):
    """Dry-run must publish only complete, provenance-bound card artifacts."""
    brief_path = tmp_path / "approved-brief.json"
    brief_path.write_text(
        json.dumps(_brief_payload(), ensure_ascii=False), encoding="utf-8"
    )
    voice_path = tmp_path / "original-voice.wav"
    _write_silent_wav(voice_path)
    voice_receipt = _write_audio_receipt(
        tmp_path / "voice-receipt.json", voice_path, kind="voice"
    )
    bgm_receipt = _write_audio_receipt(
        tmp_path / "bgm-receipt.json",
        voice_path,
        kind="bgm",
        expected_sha256="1" * 64,
    )
    output_dir = tmp_path / "episode"

    arguments = (
        "--brief",
        brief_path,
        "--output",
        output_dir,
        "--voice",
        voice_path,
        "--voice-receipt",
        voice_receipt,
        "--bgm",
        tmp_path / "missing-bgm.wav",
        "--bgm-receipt",
        bgm_receipt,
        "--dry-run",
    )
    completed = _run_cli(*arguments)

    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout)
    assert response["status"] == "dry_run_complete"
    cards = sorted((output_dir / "cards").glob("*.png"))
    assert [path.name for path in cards] == [
        f"card-{index:02d}.png" for index in range(1, 7)
    ]
    assert all(Image.open(path).size == (1080, 1920) for path in cards)
    timing = json.loads((output_dir / "timing-v1.json").read_text(encoding="utf-8"))
    receipt = json.loads(
        (output_dir / "render-receipt-v1.json").read_text(encoding="utf-8")
    )
    assert timing["total_duration_seconds"] == 50
    assert [item["sequence"] for item in timing["cards"]] == [1, 2, 3, 4, 5, 6]
    assert receipt["audio"]["planned_mode"] == "voice_only"
    assert receipt["audio"]["effective_mode"] is None
    assert receipt["audio"]["voice"]["used"] is False
    assert receipt["audio"]["bgm"]["status"] == "unavailable"
    assert receipt["benchmark_assets_used"] is False
    assert receipt["benchmark_asset_provenance_verified"] is True
    assert receipt["resolution"] == [1080, 1920]
    assert not (output_dir / "draft.mp4").exists()
    assert not (output_dir / "_private_audio").exists()

    repeated = _run_cli(*arguments)
    assert repeated.returncode == 0
    assert json.loads(repeated.stdout)["status"] == "already_complete"

    receipt["card_count"] = 10
    (output_dir / "render-receipt-v1.json").write_text(
        json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
    )
    corrupted = _run_cli(*arguments)
    assert corrupted.returncode == 3
    assert "校验失败" in json.loads(corrupted.stdout)["error"]

    receipt["card_count"] = 6
    receipt["audio"]["voice"]["benchmark_source"] = True
    (output_dir / "render-receipt-v1.json").write_text(
        json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
    )
    corrupted_provenance = _run_cli(*arguments)
    assert corrupted_provenance.returncode == 3
    assert "来源证明" in json.loads(corrupted_provenance.stdout)["error"]

    receipt["audio"]["voice"]["benchmark_source"] = False
    receipt["audio"]["voice"]["sha256"] = "0" * 63
    (output_dir / "render-receipt-v1.json").write_text(
        json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
    )
    corrupted_audio_hash = _run_cli(*arguments)
    assert corrupted_audio_hash.returncode == 3
    assert "字节绑定" in json.loads(corrupted_audio_hash.stdout)["error"]


def test_cli_hash_failure_cleans_staging_without_publishing_destination(
    tmp_path: Path,
):
    """A late validation failure must remove only staging and publish nothing."""
    brief_path = tmp_path / "approved-brief.json"
    brief_path.write_text(
        json.dumps(_brief_payload(), ensure_ascii=False), encoding="utf-8"
    )
    voice = tmp_path / "voice.wav"
    _write_silent_wav(voice)
    receipt = _write_audio_receipt(
        tmp_path / "voice-receipt.json",
        voice,
        kind="voice",
        expected_sha256="0" * 64,
    )
    output = tmp_path / "episode"

    completed = _run_cli(
        "--brief",
        brief_path,
        "--output",
        output,
        "--voice",
        voice,
        "--voice-receipt",
        receipt,
        "--dry-run",
    )

    assert completed.returncode == 3
    assert not output.exists()
    assert not list(tmp_path.glob(".episode.staging-*"))


def test_cli_refuses_partial_existing_destination_without_overwrite(tmp_path: Path):
    """An existing directory without a valid complete receipt requires intervention."""
    brief_path = tmp_path / "approved-brief.json"
    brief_path.write_text(
        json.dumps(_brief_payload(), ensure_ascii=False), encoding="utf-8"
    )
    output = tmp_path / "episode"
    output.mkdir()
    marker = output / "operator-note.txt"
    marker.write_text("keep me", encoding="utf-8")

    completed = _run_cli("--brief", brief_path, "--output", output, "--dry-run")

    assert completed.returncode == 3
    assert marker.read_text(encoding="utf-8") == "keep me"
    assert "不完整" in json.loads(completed.stdout)["error"]


def test_cli_real_render_publishes_verified_draft_receipt(tmp_path: Path):
    """Atomic real output is complete only after its MP4 binding revalidates."""
    brief_path = tmp_path / "approved-brief.json"
    brief_path.write_text(
        json.dumps(_brief_payload(duration=35), ensure_ascii=False), encoding="utf-8"
    )
    output = tmp_path / "episode"

    arguments = ("--brief", brief_path, "--output", output, "--fps", 1)
    completed = _run_cli(*arguments)

    assert completed.returncode == 0, completed.stderr
    receipt = json.loads(
        (output / "render-receipt-v1.json").read_text(encoding="utf-8")
    )
    draft = output / "draft.mp4"
    assert receipt["status"] == "render_complete"
    assert receipt["audio"]["effective_mode"] == "silent"
    assert receipt["draft"]["sha256"] == hashlib.sha256(draft.read_bytes()).hexdigest()
    assert receipt["draft"]["bytes"] == draft.stat().st_size > 0
    assert receipt["draft"]["width"] == 1080
    assert receipt["draft"]["height"] == 1920
    assert receipt["draft"]["duration_seconds"] == 35.0
    assert receipt["draft"]["fps"] == 1.0
    assert receipt["draft"]["video_codec"]
    assert receipt["draft"]["has_audio"] is False
    assert not (output / "_private_audio").exists()

    repeated = _run_cli(*arguments)
    assert repeated.returncode == 0
    assert json.loads(repeated.stdout)["status"] == "already_complete"
