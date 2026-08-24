from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import uuid

from PIL import Image


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_card_renderer import (  # noqa: E402
    CANVAS_SIZE,
    DEFAULT_STYLE_PATH,
    ORIGINAL_PALETTE,
    AudioPlan,
    CardRenderError,
    DraftReceipt,
    assemble_episode,
    audio_plan_to_dict,
    build_timing_plan,
    draft_receipt_to_dict,
    load_card_style,
    plan_audio,
    render_cards,
    verify_draft,
)
from app.services.benchmark_rewrite import (  # noqa: E402
    RewriteValidationError,
    build_rewrite_brief,
)
from app.services.benchmark_topic_catalog import BenchmarkTopic  # noqa: E402


_INPUT_FIELDS = frozenset(
    {
        "schema",
        "topic",
        "public_title",
        "target_duration_seconds",
        "evidence",
        "items",
    }
)
_TOPIC_FIELDS = frozenset(
    {
        "title",
        "duration",
        "duration_seconds",
        "public_metric",
        "abstract_topic",
        "source_label",
        "observed_at",
        "risk_flags",
    }
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2)
        output.write("\n")


def _load_brief(path: Path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CardRenderError("无法读取RewriteBrief JSON") from exc
    if not isinstance(payload, dict) or set(payload) != _INPUT_FIELDS:
        raise CardRenderError("RewriteBrief渲染输入字段不完整")
    if payload["schema"] != "benchmark-rewrite-brief-render-input-v1":
        raise CardRenderError("RewriteBrief渲染输入schema无效")
    topic_payload = payload["topic"]
    if not isinstance(topic_payload, dict) or set(topic_payload) != _TOPIC_FIELDS:
        raise CardRenderError("RewriteBrief主题字段不完整")
    try:
        observed_at = datetime.fromisoformat(
            str(topic_payload["observed_at"]).replace("Z", "+00:00")
        )
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("timezone required")
        risk_flags = topic_payload["risk_flags"]
        if not isinstance(risk_flags, list) or any(
            not isinstance(value, str) for value in risk_flags
        ):
            raise ValueError("risk_flags")
        topic = BenchmarkTopic(
            title=topic_payload["title"],
            duration=topic_payload["duration"],
            duration_seconds=topic_payload["duration_seconds"],
            public_metric=topic_payload["public_metric"],
            abstract_topic=topic_payload["abstract_topic"],
            source_label=topic_payload["source_label"],
            observed_at=observed_at,
            risk_flags=tuple(risk_flags),
        )
    except (TypeError, ValueError, KeyError) as exc:
        raise CardRenderError("RewriteBrief主题值无效") from exc
    cards = {
        "public_title": payload["public_title"],
        "target_duration_seconds": payload["target_duration_seconds"],
        "items": payload["items"],
    }
    try:
        return build_rewrite_brief(topic, payload["evidence"], cards)
    except (RewriteValidationError, TypeError, ValueError, AttributeError) as exc:
        raise CardRenderError(f"RewriteBrief未通过复验: {exc}") from None


def _optional_file_hash(path: str | None) -> str | None:
    if path is None:
        return None
    candidate = Path(path)
    return _sha256(candidate) if candidate.is_file() else "missing"


def _request_sha256(
    args: argparse.Namespace, brief_path: Path, style_path: Path
) -> str:
    payload = {
        "brief_sha256": _sha256(brief_path),
        "style_sha256": _sha256(style_path),
        "voice_path": None
        if args.voice is None
        else str(Path(args.voice).resolve(strict=False)),
        "voice_receipt_sha256": _optional_file_hash(args.voice_receipt),
        "bgm_path": None
        if args.bgm is None
        else str(Path(args.bgm).resolve(strict=False)),
        "bgm_receipt_sha256": _optional_file_hash(args.bgm_receipt),
        "dry_run": bool(args.dry_run),
        "fps": args.fps,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _audio_receipt_payload(
    planned: AudioPlan, effective: AudioPlan | None
) -> dict[str, object]:
    value = audio_plan_to_dict(effective or planned)
    mode = value.pop("mode")
    value["planned_mode"] = planned.mode
    value["effective_mode"] = None if effective is None else mode
    effective_mode = None if effective is None else effective.mode
    value["voice"]["used"] = effective_mode in {"voice_only", "voice_and_bgm"}
    value["bgm"]["used"] = effective_mode in {"bgm_only", "voice_and_bgm"}
    return value


def _benchmark_provenance_verified(audio: AudioPlan) -> bool:
    for asset in (audio.voice, audio.bgm):
        if asset.status == "not_requested":
            continue
        if (
            asset.receipt_sha256 is None
            or asset.benchmark_source is not False
            or asset.allowed_purpose != "health-card-episode-render"
            or not asset.provenance_id
        ):
            return False
    return True


def _receipt(
    *,
    status: str,
    request_sha256: str,
    rendered_cards,
    timing: dict[str, object],
    timing_sha256: str,
    planned_audio: AudioPlan,
    effective_audio: AudioPlan | None,
    draft: DraftReceipt | None,
) -> dict[str, object]:
    provenance_verified = _benchmark_provenance_verified(planned_audio)
    return {
        "schema": "benchmark-card-render-receipt-v1",
        "status": status,
        "request_sha256": request_sha256,
        "brand_name": "生活节奏看得见",
        "resolution": list(CANVAS_SIZE),
        "palette": ORIGINAL_PALETTE,
        "card_count": len(rendered_cards),
        "total_duration_seconds": timing["total_duration_seconds"],
        "timing_sha256": timing_sha256,
        "cards": [
            {
                "sequence": card.sequence,
                "file": f"cards/{card.path.name}",
                "sha256": card.sha256,
            }
            for card in rendered_cards
        ],
        "transitions": [item["transition"] for item in timing["cards"]],
        "audio": _audio_receipt_payload(planned_audio, effective_audio),
        "draft": None if draft is None else draft_receipt_to_dict(draft),
        "benchmark_asset_provenance_verified": provenance_verified,
        "benchmark_assets_used": False if provenance_verified else None,
    }


def _load_receipt(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CardRenderError("输出目录缺少可读取的完整回执") from exc
    if not isinstance(payload, dict):
        raise CardRenderError("输出目录回执根对象无效")
    return payload


def _verify_complete_output(
    root: Path, request_sha256: str, expected_audio: AudioPlan
) -> dict[str, object]:
    receipt = _load_receipt(root / "render-receipt-v1.json")
    if (
        receipt.get("schema") != "benchmark-card-render-receipt-v1"
        or receipt.get("status") not in {"dry_run_complete", "render_complete"}
        or receipt.get("request_sha256") != request_sha256
        or receipt.get("benchmark_asset_provenance_verified") is not True
        or receipt.get("benchmark_assets_used") is not False
    ):
        raise CardRenderError("输出目录回执状态、请求或来源证明不匹配")
    timing = root / "timing-v1.json"
    if not timing.is_file() or _sha256(timing) != receipt.get("timing_sha256"):
        raise CardRenderError("输出目录时间表绑定无效")
    try:
        timing_payload = json.loads(timing.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CardRenderError("输出目录时间表不可读取") from exc
    try:
        timing_total = float(timing_payload["total_duration_seconds"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CardRenderError("输出目录时间表总时长无效") from exc
    if (
        not isinstance(timing_payload, dict)
        or timing_payload.get("schema") != "benchmark-card-timing-v1"
        or timing_payload.get("total_duration_seconds")
        != receipt.get("total_duration_seconds")
        or not math.isfinite(timing_total)
        or not 35 <= timing_total <= 70
        or receipt.get("resolution") != list(CANVAS_SIZE)
        or receipt.get("palette") != ORIGINAL_PALETTE
        or receipt.get("brand_name") != "生活节奏看得见"
    ):
        raise CardRenderError("输出目录时间表或视觉合同不匹配")
    cards = receipt.get("cards")
    timing_cards = timing_payload.get("cards")
    if (
        not isinstance(cards, list)
        or not isinstance(timing_cards, list)
        or not 6 <= len(cards) <= 10
        or len(timing_cards) != len(cards)
        or receipt.get("card_count") != len(cards)
        or receipt.get("transitions")
        != [item.get("transition") for item in timing_cards if isinstance(item, dict)]
    ):
        raise CardRenderError("输出目录卡片回执无效")
    previous_end = 0.0
    for sequence, (card, timing_card) in enumerate(
        zip(cards, timing_cards, strict=True), start=1
    ):
        expected_file = f"cards/card-{sequence:02d}.png"
        if (
            not isinstance(card, dict)
            or not isinstance(timing_card, dict)
            or card.get("sequence") != sequence
            or card.get("file") != expected_file
            or timing_card.get("sequence") != sequence
            or timing_card.get("file") != expected_file
        ):
            raise CardRenderError("输出目录卡片顺序绑定无效")
        try:
            start = float(timing_card["start_seconds"])
            end = float(timing_card["end_seconds"])
            duration = float(timing_card["duration_seconds"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CardRenderError("输出目录卡片时间字段无效") from exc
        if (
            not all(math.isfinite(value) for value in (start, end, duration))
            or duration <= 0
            or end <= start
            or abs(start - previous_end) > 0.001
            or abs((end - start) - duration) > 0.001
            or timing_card.get("transition") not in {"cut", "fade", "slow_scale"}
        ):
            raise CardRenderError("输出目录卡片时间边界无效")
        previous_end = end
        card_path = root / "cards" / f"card-{sequence:02d}.png"
        if not card_path.is_file() or _sha256(card_path) != card.get("sha256"):
            raise CardRenderError("输出目录卡片字节绑定无效")
        try:
            with Image.open(card_path) as image:
                dimensions = image.size
                image.verify()
        except (OSError, ValueError) as exc:
            raise CardRenderError("输出目录卡片图片无效") from exc
        if dimensions != CANVAS_SIZE:
            raise CardRenderError("输出目录卡片尺寸无效")
    if abs(previous_end - timing_total) > 0.001:
        raise CardRenderError("输出目录时间表末尾无效")
    audio = receipt.get("audio")
    if not isinstance(audio, dict):
        raise CardRenderError("输出目录音频回执无效")
    allowed_audio_modes = {"silent", "voice_only", "bgm_only", "voice_and_bgm"}
    if (
        audio.get("planned_mode") != expected_audio.mode
        or audio.get("planned_mode") not in allowed_audio_modes
        or not (
            isinstance(audio.get("warnings"), list)
            and all(isinstance(item, str) for item in audio["warnings"])
        )
    ):
        raise CardRenderError("输出目录音频计划无效")
    effective_mode = audio.get("effective_mode")
    if receipt["status"] == "dry_run_complete" and effective_mode is not None:
        raise CardRenderError("dry-run不得声明实际使用音频")
    if receipt["status"] == "render_complete" and effective_mode not in {
        "silent",
        "voice_only",
        "bgm_only",
        "voice_and_bgm",
    }:
        raise CardRenderError("成片缺少实际音频模式")
    expected_audio_payload = audio_plan_to_dict(expected_audio)
    audit_fields = (
        "asset_kind",
        "filename",
        "sha256",
        "duration_seconds",
        "receipt_sha256",
        "rights_basis",
        "provenance_id",
        "benchmark_source",
        "allowed_purpose",
        "approved_by",
    )
    for kind, modes in {
        "voice": {"voice_only", "voice_and_bgm"},
        "bgm": {"bgm_only", "voice_and_bgm"},
    }.items():
        asset = audio.get(kind)
        if not isinstance(asset, dict) or asset.get("used") is not (
            effective_mode in modes
        ):
            raise CardRenderError("输出目录音频使用状态不一致")
        status = asset.get("status")
        if status not in {"not_requested", "unavailable", "ready", "runtime_failed"}:
            raise CardRenderError("输出目录音频状态无效")
        expected_asset = expected_audio_payload[kind]
        expected_status = expected_asset["status"]
        if any(asset.get(field) != expected_asset.get(field) for field in audit_fields):
            raise CardRenderError("输出目录音频审计字段与当前批准清单不匹配")
        if (
            expected_status == "ready" and status not in {"ready", "runtime_failed"}
        ) or (expected_status != "ready" and status != expected_status):
            raise CardRenderError("输出目录音频状态与当前请求不匹配")
        if status == "not_requested":
            provenance_fields = (
                "filename",
                "sha256",
                "duration_seconds",
                "receipt_sha256",
                "rights_basis",
                "provenance_id",
                "benchmark_source",
                "allowed_purpose",
                "approved_by",
            )
            if any(asset.get(field) is not None for field in provenance_fields):
                raise CardRenderError("未请求音频不得声明来源证明")
        elif (
            not isinstance(asset.get("filename"), str)
            or not asset["filename"].strip()
            or not _is_sha256(asset.get("receipt_sha256"))
            or asset.get("rights_basis")
            not in {"original_creation", "licensed_library"}
            or not isinstance(asset.get("provenance_id"), str)
            or not asset["provenance_id"].strip()
            or asset.get("benchmark_source") is not False
            or asset.get("allowed_purpose") != "health-card-episode-render"
            or not isinstance(asset.get("approved_by"), str)
            or not asset["approved_by"].strip()
        ):
            raise CardRenderError("输出目录音频来源证明无效")
        duration = asset.get("duration_seconds")
        byte_bound = (
            status in {"ready", "runtime_failed"}
            and _is_sha256(asset.get("sha256"))
            and not isinstance(duration, bool)
            and isinstance(duration, (int, float))
            and math.isfinite(float(duration))
            and duration > 0
        )
        if status in {"ready", "runtime_failed"} and not byte_bound:
            raise CardRenderError("实际使用音频缺少字节绑定")
        if status == "unavailable" and (
            asset.get("sha256") is not None or duration is not None
        ):
            raise CardRenderError("不可用音频不得声明字节绑定")
        if asset.get("used") and status != "ready":
            raise CardRenderError("实际使用音频状态无效")
    if (root / "_private_audio").exists():
        raise CardRenderError("输出目录不得包含私有音频暂存")
    draft_payload = receipt.get("draft")
    if receipt["status"] == "render_complete":
        if (
            not isinstance(draft_payload, dict)
            or draft_payload.get("file") != "draft.mp4"
        ):
            raise CardRenderError("输出目录缺少成片回执")
        required_draft_fields = {
            "file",
            "sha256",
            "bytes",
            "width",
            "height",
            "duration_seconds",
            "fps",
            "video_codec",
            "has_audio",
        }
        try:
            draft_duration = draft_payload["duration_seconds"]
            draft_fps = draft_payload["fps"]
            valid_draft_metadata = (
                set(draft_payload) == required_draft_fields
                and _is_sha256(draft_payload["sha256"])
                and isinstance(draft_payload["bytes"], int)
                and not isinstance(draft_payload["bytes"], bool)
                and draft_payload["bytes"] > 0
                and isinstance(draft_payload["width"], int)
                and not isinstance(draft_payload["width"], bool)
                and draft_payload["width"] == CANVAS_SIZE[0]
                and isinstance(draft_payload["height"], int)
                and not isinstance(draft_payload["height"], bool)
                and draft_payload["height"] == CANVAS_SIZE[1]
                and isinstance(draft_duration, (int, float))
                and not isinstance(draft_duration, bool)
                and math.isfinite(float(draft_duration))
                and 35 <= draft_duration <= 70
                and isinstance(draft_fps, (int, float))
                and not isinstance(draft_fps, bool)
                and math.isfinite(float(draft_fps))
                and float(draft_fps).is_integer()
                and 1 <= draft_fps <= 60
                and (
                    draft_payload["video_codec"] is None
                    or (
                        isinstance(draft_payload["video_codec"], str)
                        and bool(draft_payload["video_codec"].strip())
                    )
                )
                and isinstance(draft_payload["has_audio"], bool)
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            valid_draft_metadata = False
        if not valid_draft_metadata:
            raise CardRenderError("输出目录成片回执元数据无效")
        measured = verify_draft(
            root / "draft.mp4",
            expected_duration=float(receipt["total_duration_seconds"]),
            expected_fps=int(draft_fps),
        )
        measured_payload = draft_receipt_to_dict(measured)
        if measured_payload != draft_payload:
            raise CardRenderError("输出目录成片字节或探测绑定无效")
    elif draft_payload is not None or (root / "draft.mp4").exists():
        raise CardRenderError("dry-run输出不得包含成片")
    return receipt


def _remove_staging(staging: Path, destination: Path) -> None:
    if not staging.exists():
        return
    resolved_staging = staging.resolve()
    resolved_parent = destination.parent.resolve()
    if (
        resolved_staging.parent != resolved_parent
        or not resolved_staging.name.startswith(f".{destination.name}.staging-")
    ):
        raise CardRenderError("拒绝清理未验证的暂存目录")
    shutil.rmtree(resolved_staging)


def _plan_requested_audio(args: argparse.Namespace, staging_dir: Path) -> AudioPlan:
    return plan_audio(
        voice_path=args.voice,
        voice_receipt=args.voice_receipt,
        bgm_path=args.bgm,
        bgm_receipt=args.bgm_receipt,
        staging_dir=staging_dir,
    )


def _response(
    status: str,
    destination: Path,
    card_count: int,
    duration: object,
    audio_mode: object,
) -> None:
    print(
        json.dumps(
            {
                "status": status,
                "output": str(destination),
                "card_count": card_count,
                "duration_seconds": duration,
                "audio_mode": audio_mode,
            },
            ensure_ascii=False,
        )
    )


def build(args: argparse.Namespace) -> int:
    brief_path = Path(args.brief).resolve()
    brief = _load_brief(brief_path)
    destination = Path(args.output).resolve()
    style_path = Path(args.style).resolve() if args.style else DEFAULT_STYLE_PATH
    load_card_style(style_path)
    request_sha256 = _request_sha256(args, brief_path, style_path)

    if destination.exists():
        try:
            with TemporaryDirectory(
                prefix=f".{destination.name}.audio-audit-", dir=destination.parent
            ) as audio_staging:
                expected_audio = _plan_requested_audio(args, Path(audio_staging))
                existing = _verify_complete_output(
                    destination, request_sha256, expected_audio
                )
        except CardRenderError as exc:
            raise CardRenderError(
                f"输出目录不完整或校验失败，未覆盖，请人工处理: {exc}"
            ) from None
        mode = existing["audio"].get("effective_mode") or existing["audio"].get(
            "planned_mode"
        )
        _response(
            "already_complete",
            destination,
            int(existing["card_count"]),
            existing["total_duration_seconds"],
            mode,
        )
        return 0

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".{destination.name}.staging-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        rendered_cards = render_cards(brief, staging / "cards", style_path=style_path)
        timing = build_timing_plan(brief, rendered_cards)
        timing_path = staging / "timing-v1.json"
        _write_json(timing_path, timing)
        planned_audio = _plan_requested_audio(args, staging / "_private_audio")
        effective_audio = None
        draft_receipt = None
        status = "dry_run_complete"
        if not args.dry_run:
            assembly = assemble_episode(
                rendered_cards,
                timing,
                staging / "draft.mp4",
                planned_audio,
                fps=args.fps,
            )
            effective_audio = assembly.audio
            draft_receipt = assembly.draft
            status = "render_complete"
        private_audio = staging / "_private_audio"
        if private_audio.exists():
            shutil.rmtree(private_audio)
        receipt = _receipt(
            status=status,
            request_sha256=request_sha256,
            rendered_cards=rendered_cards,
            timing=timing,
            timing_sha256=_sha256(timing_path),
            planned_audio=planned_audio,
            effective_audio=effective_audio,
            draft=draft_receipt,
        )
        _write_json(staging / "render-receipt-v1.json", receipt)
        _verify_complete_output(staging, request_sha256, planned_audio)
        os.replace(staging, destination)
    except BaseException:
        _remove_staging(staging, destination)
        raise

    mode = effective_audio.mode if effective_audio is not None else planned_audio.mode
    _response(
        status, destination, len(rendered_cards), timing["total_duration_seconds"], mode
    )
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="用原创卡片视觉生成经复核的泛健康短视频"
    )
    parser.add_argument("--brief", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--style")
    parser.add_argument("--voice")
    parser.add_argument("--voice-receipt")
    parser.add_argument("--bgm")
    parser.add_argument("--bgm-receipt")
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        return build(_parser().parse_args(argv))
    except (CardRenderError, OSError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
