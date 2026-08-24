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


def _brief_payload() -> dict[str, object]:
    snapshot = f"成年人日常记录可采用固定条件。{SUPPORTING_PASSAGE}"
    claims = [
        "起床后在相近条件下记录一次。",
        "把当天的睡眠时长一并记下。",
        "留意前一天的饮食时间是否不同。",
        "观察当天活动量有没有明显变化。",
        "用同一种方式连续记录七天。",
        "再比较这一周记录里的变化范围。",
    ]
    return {
        "schema": "benchmark-rewrite-brief-render-input-v1",
        "topic": {
            "title": "短期体重变化的观察角度",
            "duration": "00:50",
            "duration_seconds": 50,
            "public_metric": 128000,
            "abstract_topic": "日常记录与趋势观察",
            "source_label": "公开账号页可见条目",
            "observed_at": "2026-08-24T00:00:00+00:00",
            "risk_flags": [],
        },
        "public_title": "体重变化，先看一周趋势",
        "target_duration_seconds": 50,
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
            for claim in claims
        ],
    }


def _write_silent_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 2000)


def test_cli_dry_run_writes_ordered_cards_timing_and_voice_only_receipt(tmp_path: Path):
    """Dry-run must exercise real parsing/rendering and safely omit only the MP4."""
    brief_path = tmp_path / "approved-brief.json"
    brief_path.write_text(
        json.dumps(_brief_payload(), ensure_ascii=False), encoding="utf-8"
    )
    voice_path = tmp_path / "original-voice.wav"
    _write_silent_wav(voice_path)
    output_dir = tmp_path / "episode"

    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--brief",
            str(brief_path),
            "--output",
            str(output_dir),
            "--voice",
            str(voice_path),
            "--voice-rights",
            "original",
            "--bgm",
            str(tmp_path / "missing-bgm.wav"),
            "--bgm-rights",
            "licensed",
            "--dry-run",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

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
    assert receipt["audio"]["mode"] == "voice_only"
    assert receipt["audio"]["bgm"]["status"] == "unavailable"
    assert receipt["resolution"] == [1080, 1920]
    assert not (output_dir / "draft.mp4").exists()
