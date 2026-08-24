from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys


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
    CardRenderError,
    assemble_episode,
    audio_plan_to_dict,
    build_timing_plan,
    load_card_style,
    plan_audio,
    render_cards,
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
    except RewriteValidationError as exc:
        raise CardRenderError(f"RewriteBrief未通过复验: {exc}") from exc


def _receipt(
    *,
    status: str,
    rendered_cards,
    timing: dict[str, object],
    audio,
    draft: Path | None,
) -> dict[str, object]:
    return {
        "schema": "benchmark-card-render-receipt-v1",
        "status": status,
        "brand_name": "生活节奏看得见",
        "resolution": list(CANVAS_SIZE),
        "palette": ORIGINAL_PALETTE,
        "card_count": len(rendered_cards),
        "total_duration_seconds": timing["total_duration_seconds"],
        "cards": [
            {
                "sequence": card.sequence,
                "file": f"cards/{card.path.name}",
                "sha256": card.sha256,
            }
            for card in rendered_cards
        ],
        "transitions": [item["transition"] for item in timing["cards"]],
        "audio": audio_plan_to_dict(audio),
        "draft": None if draft is None else draft.name,
        "benchmark_assets_used": False,
    }


def build(args: argparse.Namespace) -> int:
    brief = _load_brief(Path(args.brief))
    destination = Path(args.output).resolve()
    if destination.exists():
        raise CardRenderError("输出目录已存在")
    style_path = Path(args.style) if args.style else DEFAULT_STYLE_PATH
    load_card_style(style_path)
    destination.mkdir(parents=True)
    rendered_cards = render_cards(brief, destination / "cards", style_path=style_path)
    timing = build_timing_plan(brief, rendered_cards)
    audio = plan_audio(
        voice_path=args.voice,
        voice_rights=args.voice_rights,
        bgm_path=args.bgm,
        bgm_rights=args.bgm_rights,
    )
    _write_json(destination / "timing-v1.json", timing)
    draft = None
    status = "dry_run_complete"
    if not args.dry_run:
        draft = destination / "draft.mp4"
        audio = assemble_episode(rendered_cards, timing, draft, audio, fps=args.fps)
        status = "render_complete"
    receipt = _receipt(
        status=status,
        rendered_cards=rendered_cards,
        timing=timing,
        audio=audio,
        draft=draft,
    )
    _write_json(destination / "render-receipt-v1.json", receipt)
    print(
        json.dumps(
            {
                "status": status,
                "output": str(destination),
                "card_count": len(rendered_cards),
                "duration_seconds": timing["total_duration_seconds"],
                "audio_mode": audio.mode,
            },
            ensure_ascii=False,
        )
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
    parser.add_argument(
        "--voice-rights",
        choices=("original", "licensed"),
        help="声明旁白为原创或独立授权，且不是基准音频",
    )
    parser.add_argument("--bgm")
    parser.add_argument(
        "--bgm-rights",
        choices=("original", "licensed"),
        help="声明配乐为原创或独立授权，且不是基准音乐",
    )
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
