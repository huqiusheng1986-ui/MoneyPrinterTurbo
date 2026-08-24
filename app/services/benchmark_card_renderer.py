"""Original, deterministic health-card rendering and episode assembly.

The renderer accepts only Task 2's validated ``RewriteBrief`` model.  Its
visual system is defined locally with generated texture and geometry: no
benchmark raster, branding, paper texture, script, audio, or music is an
input to card rendering.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import random
from types import MappingProxyType
from typing import Mapping

from PIL import Image, ImageDraw, ImageFont

from app.services.benchmark_rewrite import RewriteBrief
from app.utils import utils


CANVAS_SIZE = (1080, 1920)
SAFE_TEXT_REGION = (80, 100, 1000, 1780)
ORIGINAL_PALETTE = {
    "cream": "#F3E6CE",
    "deep_teal": "#123F43",
    "coral": "#D96C5F",
    "mustard": "#D5A43A",
    "sage": "#78917C",
    "ink": "#263638",
}
ALLOWED_TRANSITIONS = frozenset({"cut", "fade", "slow_scale"})
DEFAULT_STYLE_PATH = (
    Path(__file__).resolve().parents[2]
    / "09_泛健康日更"
    / "branding"
    / "生活节奏看得见"
    / "benchmark-replica-card-v1.json"
)

_STYLE_FIELDS = frozenset(
    {
        "schema",
        "brand_name",
        "canvas",
        "safe_text_region",
        "palette",
        "accent_cycle",
        "texture",
        "geometry",
    }
)
_PALETTE_FIELDS = frozenset(ORIGINAL_PALETTE)
_ALLOWED_RIGHTS = frozenset({"original", "licensed"})
_BENCHMARK_ACCOUNT_NAME = "心上解忧铺减脂观"


class CardRenderError(ValueError):
    """Raised when a brief, style, output, or media declaration is unsafe."""


@dataclass(frozen=True, slots=True)
class CardStyle:
    brand_name: str
    palette: Mapping[str, str]
    accent_cycle: tuple[str, ...]
    texture_seed: int
    texture_density: int


@dataclass(frozen=True, slots=True)
class RenderedCard:
    path: Path
    sequence: int
    claim: str
    accent: str
    text_boxes: Mapping[str, tuple[int, int, int, int]]
    sha256: str


@dataclass(frozen=True, slots=True)
class AudioAssetPlan:
    kind: str
    path: Path | None
    filename: str | None
    status: str
    rights: str | None
    sha256: str | None
    duration_seconds: float | None


@dataclass(frozen=True, slots=True)
class AudioPlan:
    mode: str
    voice: AudioAssetPlan
    bgm: AudioAssetPlan
    warnings: tuple[str, ...]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_approved_brief(brief: RewriteBrief) -> None:
    if not isinstance(brief, RewriteBrief):
        raise CardRenderError("必须提供已验证的RewriteBrief")
    if not 6 <= len(brief.cards) <= 10:
        raise CardRenderError("卡片数量必须在6到10之间")
    if not 35 <= brief.target_duration_seconds <= 70:
        raise CardRenderError("目标时长必须在35到70秒之间")
    if not brief.evidence or any(
        evidence.medical_review_status != "approved"
        or evidence.medical_review_receipt is None
        for evidence in brief.evidence
    ):
        raise CardRenderError("渲染仅接受已完成人工医学复核的RewriteBrief")
    public_copy = (brief.public_title, *(card.claim for card in brief.cards))
    if any(_BENCHMARK_ACCOUNT_NAME in value for value in public_copy):
        raise CardRenderError("公开卡片不得包含基准品牌")


def _require_hex_color(value: object, label: str) -> str:
    if not isinstance(value, str) or len(value) != 7 or value[0] != "#":
        raise CardRenderError(f"{label}必须是#RRGGBB颜色")
    try:
        int(value[1:], 16)
    except ValueError as exc:
        raise CardRenderError(f"{label}必须是#RRGGBB颜色") from exc
    return value.upper()


def load_card_style(path: str | Path = DEFAULT_STYLE_PATH) -> CardStyle:
    """Load the closed original style schema; asset/file references are invalid."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CardRenderError("无法读取原创卡片样式") from exc
    if not isinstance(payload, dict) or set(payload) != _STYLE_FIELDS:
        raise CardRenderError("原创卡片样式字段不完整")
    if payload["schema"] != "original-health-card-style-v1":
        raise CardRenderError("原创卡片样式schema无效")
    if payload["brand_name"] != "生活节奏看得见":
        raise CardRenderError("卡片品牌必须使用项目原创品牌")
    if _BENCHMARK_ACCOUNT_NAME in json.dumps(payload, ensure_ascii=False):
        raise CardRenderError("卡片样式不得包含基准品牌")
    if payload["canvas"] != {"width": 1080, "height": 1920}:
        raise CardRenderError("卡片画布必须为1080x1920")
    if payload["safe_text_region"] != list(SAFE_TEXT_REGION):
        raise CardRenderError("卡片安全文本区域无效")
    palette_payload = payload["palette"]
    if not isinstance(palette_payload, dict) or set(palette_payload) != _PALETTE_FIELDS:
        raise CardRenderError("原创调色板字段不完整")
    palette = {
        name: _require_hex_color(value, f"palette.{name}")
        for name, value in palette_payload.items()
    }
    if palette != ORIGINAL_PALETTE:
        raise CardRenderError("卡片必须使用已批准的原创调色板")
    accent_cycle = payload["accent_cycle"]
    if (
        not isinstance(accent_cycle, list)
        or not accent_cycle
        or any(name not in {"coral", "mustard", "sage"} for name in accent_cycle)
    ):
        raise CardRenderError("强调色循环无效")
    texture = payload["texture"]
    if (
        not isinstance(texture, dict)
        or set(texture) != {"kind", "seed", "density"}
        or texture["kind"] != "generated-speckle-v1"
        or isinstance(texture["seed"], bool)
        or not isinstance(texture["seed"], int)
        or isinstance(texture["density"], bool)
        or not isinstance(texture["density"], int)
        or not 0 <= texture["density"] <= 2000
    ):
        raise CardRenderError("生成纹理配置无效")
    if payload["geometry"] != {"kind": "orbit-ribbon-v1"}:
        raise CardRenderError("原创几何配置无效")
    return CardStyle(
        brand_name=payload["brand_name"],
        palette=MappingProxyType(palette),
        accent_cycle=tuple(accent_cycle),
        texture_seed=texture["seed"],
        texture_density=texture["density"],
    )


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = Path(utils.font_dir()) / name
    try:
        return ImageFont.truetype(str(path), size=size)
    except OSError as exc:
        raise CardRenderError(f"缺少卡片字体: {name}") from exc


def _wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int
) -> str:
    lines: list[str] = []
    current = ""
    for character in text.strip():
        if character == "\n":
            if current:
                lines.append(current)
            current = ""
            continue
        candidate = current + character
        width = draw.textbbox((0, 0), candidate, font=font)[2]
        if current and width > max_width:
            lines.append(current)
            current = character
        else:
            current = candidate
    if current:
        lines.append(current)
    return "\n".join(lines)


def _draw_fitted_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    bounds: tuple[int, int, int, int],
    *,
    font_name: str,
    max_size: int,
    min_size: int,
    fill: str,
    spacing: int,
) -> tuple[int, int, int, int]:
    left, top, right, bottom = bounds
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_name, size)
        wrapped = _wrap_text(draw, text, font, right - left)
        measured = draw.multiline_textbbox(
            (0, 0), wrapped, font=font, spacing=spacing, align="center"
        )
        width = measured[2] - measured[0]
        height = measured[3] - measured[1]
        if width <= right - left and height <= bottom - top:
            x = round(left + ((right - left) - width) / 2 - measured[0])
            y = round(top + ((bottom - top) - height) / 2 - measured[1])
            draw.multiline_text(
                (x, y), wrapped, font=font, fill=fill, spacing=spacing, align="center"
            )
            actual = draw.multiline_textbbox(
                (x, y), wrapped, font=font, spacing=spacing, align="center"
            )
            return tuple(int(value) for value in actual)
    raise CardRenderError("卡片文字过长，无法放入安全区域")


def _draw_generated_background(
    image: Image.Image, draw: ImageDraw.ImageDraw, style: CardStyle, sequence: int
) -> None:
    draw.rectangle((0, 0, *CANVAS_SIZE), fill=style.palette["cream"])
    random_source = random.Random(style.texture_seed + sequence * 104729)
    texture_colors = ("#E8D9BE", "#FAF1DF", "#D9CBAF")
    for _ in range(style.texture_density):
        x = random_source.randrange(CANVAS_SIZE[0])
        y = random_source.randrange(CANVAS_SIZE[1])
        radius = 1 if random_source.random() < 0.88 else 2
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=random_source.choice(texture_colors),
        )
    accent = style.palette[style.accent_cycle[(sequence - 1) % len(style.accent_cycle)]]
    draw.rounded_rectangle((-90, 1260, 290, 2020), radius=190, fill=accent)
    draw.arc((710, -170, 1210, 330), 12, 228, fill=style.palette["deep_teal"], width=22)
    draw.ellipse((860, 1450, 1005, 1595), outline=accent, width=18)
    draw.line((780, 1640, 1000, 1640), fill=style.palette["deep_teal"], width=8)


def _render_one_card(
    brief: RewriteBrief,
    output_path: Path,
    style: CardStyle,
    sequence: int,
) -> RenderedCard:
    card = brief.cards[sequence - 1]
    accent = style.palette[style.accent_cycle[(sequence - 1) % len(style.accent_cycle)]]
    image = Image.new("RGB", CANVAS_SIZE, style.palette["cream"])
    draw = ImageDraw.Draw(image)
    _draw_generated_background(image, draw, style, sequence)
    text_boxes: dict[str, tuple[int, int, int, int]] = {}
    text_boxes["brand"] = _draw_fitted_text(
        draw,
        style.brand_name,
        (96, 118, 520, 180),
        font_name="MicrosoftYaHeiBold.ttc",
        max_size=34,
        min_size=26,
        fill=style.palette["deep_teal"],
        spacing=6,
    )
    text_boxes["sequence"] = _draw_fitted_text(
        draw,
        f"{sequence:02d} / {len(brief.cards):02d}",
        (720, 118, 970, 180),
        font_name="BeVietnamPro-Bold.ttf",
        max_size=31,
        min_size=24,
        fill=style.palette["deep_teal"],
        spacing=6,
    )
    draw.rounded_rectangle((96, 232, 230, 251), radius=9, fill=accent)
    text_boxes["title"] = _draw_fitted_text(
        draw,
        brief.public_title,
        (96, 290, 970, 560),
        font_name="MicrosoftYaHeiBold.ttc",
        max_size=70,
        min_size=42,
        fill=style.palette["deep_teal"],
        spacing=24,
    )
    text_boxes["claim"] = _draw_fitted_text(
        draw,
        card.claim,
        (128, 690, 952, 1280),
        font_name="MicrosoftYaHeiBold.ttc",
        max_size=84,
        min_size=40,
        fill=style.palette["ink"],
        spacing=30,
    )
    evidence = brief.evidence[card.evidence_index]
    text_boxes["source"] = _draw_fitted_text(
        draw,
        f"资料核验 · {evidence.publisher}",
        (300, 1570, 970, 1660),
        font_name="MicrosoftYaHeiNormal.ttc",
        max_size=27,
        min_size=21,
        fill=style.palette["deep_teal"],
        spacing=8,
    )
    text_boxes["note"] = _draw_fitted_text(
        draw,
        "记录是为了看趋势，不替代专业判断",
        (300, 1680, 970, 1765),
        font_name="MicrosoftYaHeiNormal.ttc",
        max_size=25,
        min_size=20,
        fill=style.palette["ink"],
        spacing=8,
    )
    safe_left, safe_top, safe_right, safe_bottom = SAFE_TEXT_REGION
    if any(
        left < safe_left or top < safe_top or right > safe_right or bottom > safe_bottom
        for left, top, right, bottom in text_boxes.values()
    ):
        raise CardRenderError("卡片文字超出安全区域")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="PNG", optimize=False, compress_level=9)
    return RenderedCard(
        path=output_path,
        sequence=sequence,
        claim=card.claim,
        accent=accent,
        text_boxes=MappingProxyType(text_boxes),
        sha256=_sha256(output_path),
    )


def render_cards(
    brief: RewriteBrief,
    output_dir: str | Path,
    *,
    style_path: str | Path = DEFAULT_STYLE_PATH,
) -> tuple[RenderedCard, ...]:
    """Render six to ten ordered 1080x1920 PNG cards."""
    _require_approved_brief(brief)
    style = load_card_style(style_path)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise CardRenderError("卡片输出目录必须为空")
    return tuple(
        _render_one_card(
            brief,
            destination / f"card-{sequence:02d}.png",
            style,
            sequence,
        )
        for sequence in range(1, len(brief.cards) + 1)
    )


def build_timing_plan(
    brief: RewriteBrief, rendered_cards: tuple[RenderedCard, ...]
) -> dict[str, object]:
    """Build a deterministic, ordered plan whose final boundary is exact."""
    _require_approved_brief(brief)
    if len(rendered_cards) != len(brief.cards) or any(
        rendered.sequence != index
        for index, rendered in enumerate(rendered_cards, start=1)
    ):
        raise CardRenderError("渲染卡片顺序与RewriteBrief不一致")
    transitions = ("cut", "fade", "slow_scale")
    duration = brief.target_duration_seconds
    cards: list[dict[str, object]] = []
    for index, rendered in enumerate(rendered_cards):
        start = round(index * duration / len(rendered_cards), 3)
        end = round((index + 1) * duration / len(rendered_cards), 3)
        cards.append(
            {
                "sequence": rendered.sequence,
                "file": f"cards/{rendered.path.name}",
                "start_seconds": start,
                "end_seconds": end,
                "duration_seconds": round(end - start, 3),
                "transition": transitions[index % len(transitions)],
            }
        )
    return {
        "schema": "benchmark-card-timing-v1",
        "total_duration_seconds": duration,
        "cards": cards,
    }


def _probe_audio(
    kind: str, path: str | Path | None, rights: str | None
) -> AudioAssetPlan:
    if path is None:
        if rights is not None:
            raise CardRenderError(f"{kind}未提供文件时不得声明来源")
        return AudioAssetPlan(kind, None, None, "not_requested", None, None, None)
    if rights not in _ALLOWED_RIGHTS:
        raise CardRenderError(f"{kind}必须声明original或licensed且不得来自基准内容")
    candidate = Path(path)
    if not candidate.is_file():
        return AudioAssetPlan(
            kind, None, candidate.name, "unavailable", rights, None, None
        )
    try:
        from moviepy import AudioFileClip

        with AudioFileClip(str(candidate)) as clip:
            duration = round(float(clip.duration), 3)
        if duration <= 0:
            raise ValueError("empty audio")
    except Exception:
        return AudioAssetPlan(
            kind, None, candidate.name, "unavailable", rights, None, None
        )
    return AudioAssetPlan(
        kind=kind,
        path=candidate.resolve(),
        filename=candidate.name,
        status="ready",
        rights=rights,
        sha256=_sha256(candidate),
        duration_seconds=duration,
    )


def plan_audio(
    *,
    voice_path: str | Path | None = None,
    voice_rights: str | None = None,
    bgm_path: str | Path | None = None,
    bgm_rights: str | None = None,
) -> AudioPlan:
    """Probe optional original/licensed audio and choose a fail-safe mode."""
    voice = _probe_audio("voice", voice_path, voice_rights)
    bgm = _probe_audio("bgm", bgm_path, bgm_rights)
    warnings: list[str] = []
    if bgm.status == "unavailable":
        warnings.append(
            "bgm_unavailable_fallback_to_voice_only"
            if voice.status == "ready"
            else "bgm_unavailable_fallback_to_silent"
        )
    if voice.status == "unavailable":
        warnings.append(
            "voice_unavailable_fallback_to_bgm_only"
            if bgm.status == "ready"
            else "voice_unavailable_fallback_to_silent"
        )
    if voice.status == "ready" and bgm.status == "ready":
        mode = "voice_and_bgm"
    elif voice.status == "ready":
        mode = "voice_only"
    elif bgm.status == "ready":
        mode = "bgm_only"
    else:
        mode = "silent"
    return AudioPlan(mode, voice, bgm, tuple(warnings))


def _without_bgm(audio: AudioPlan) -> AudioPlan:
    bgm = replace(audio.bgm, path=None, status="unavailable")
    mode = "voice_only" if audio.voice.status == "ready" else "silent"
    warning = (
        "bgm_decode_failed_fallback_to_voice_only"
        if mode == "voice_only"
        else "bgm_decode_failed_fallback_to_silent"
    )
    return AudioPlan(mode, audio.voice, bgm, (*audio.warnings, warning))


def assemble_episode(
    rendered_cards: tuple[RenderedCard, ...],
    timing_plan: Mapping[str, object],
    output_path: str | Path,
    audio: AudioPlan,
    *,
    fps: int = 24,
) -> AudioPlan:
    """Encode the planned cards with only cut/fade/slow-scale transitions."""
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 60:
        raise CardRenderError("fps必须在1到60之间")
    timing_cards = timing_plan.get("cards")
    if not isinstance(timing_cards, list) or len(timing_cards) != len(rendered_cards):
        raise CardRenderError("时间表与卡片数量不一致")

    from moviepy import (
        AudioFileClip,
        CompositeAudioClip,
        ImageClip,
        afx,
        concatenate_videoclips,
    )

    from app.services import video
    from app.services.utils import video_effects

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        clips = []
        for rendered, timing in zip(rendered_cards, timing_cards, strict=True):
            transition = timing.get("transition")
            if transition not in ALLOWED_TRANSITIONS:
                raise CardRenderError("时间表包含未允许的转场")
            duration = float(timing["duration_seconds"])
            clip = ImageClip(str(rendered.path)).with_duration(duration)
            if transition == "fade":
                clip = video_effects.fadein_transition(clip, min(0.35, duration / 4))
            elif transition == "slow_scale":
                clip = video_effects.zoomin_transition(clip, duration)
            clips.append(clip)
            stack.callback(clip.close)
        episode = concatenate_videoclips(clips, method="compose")
        stack.callback(episode.close)

        effective_audio = audio
        voice_clip = None
        if audio.voice.status == "ready" and audio.voice.path is not None:
            voice_clip = stack.enter_context(AudioFileClip(str(audio.voice.path)))
        bgm_clip = None
        if audio.bgm.status == "ready" and audio.bgm.path is not None:
            try:
                bgm_source = stack.enter_context(AudioFileClip(str(audio.bgm.path)))
                bgm_clip = bgm_source.with_effects(
                    [
                        afx.AudioLoop(
                            duration=float(timing_plan["total_duration_seconds"])
                        ),
                        afx.MultiplyVolume(0.12),
                        afx.AudioFadeOut(2),
                    ]
                )
            except Exception:
                effective_audio = _without_bgm(audio)
                bgm_clip = None
        audio_clips = [clip for clip in (voice_clip, bgm_clip) if clip is not None]
        if audio_clips:
            final_audio = (
                audio_clips[0]
                if len(audio_clips) == 1
                else CompositeAudioClip(audio_clips)
            )
            if len(audio_clips) > 1:
                stack.callback(final_audio.close)
            episode_with_audio = episode.with_audio(final_audio)
            stack.callback(episode_with_audio.close)
        else:
            episode_with_audio = episode
        kwargs: dict[str, object] = {"fps": fps, "logger": None, "threads": 2}
        if audio_clips:
            kwargs.update({"audio_codec": "aac", "audio_bitrate": "192k"})
        else:
            kwargs["audio"] = False
        video._write_videofile_with_codec_fallback(
            episode_with_audio,
            str(output),
            codec=video._get_configured_video_codec(),
            **kwargs,
        )
        return effective_audio


def audio_plan_to_dict(audio: AudioPlan) -> dict[str, object]:
    def asset(value: AudioAssetPlan) -> dict[str, object]:
        return {
            "status": value.status,
            "filename": value.filename,
            "rights_declaration": value.rights,
            "sha256": value.sha256,
            "duration_seconds": value.duration_seconds,
        }

    return {
        "mode": audio.mode,
        "voice": asset(audio.voice),
        "bgm": asset(audio.bgm),
        "warnings": list(audio.warnings),
    }
