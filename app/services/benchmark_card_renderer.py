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
import math
import os
from pathlib import Path
import random
import re
from types import MappingProxyType
from typing import Mapping

from PIL import Image, ImageDraw, ImageFont

from app.services.benchmark_rewrite import (
    RewriteBrief,
    RewriteValidationError,
    verify_approved_rewrite_brief,
)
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
EDITORIAL_PALETTE = {
    "cream": "#EFEFEB",
    "deep_teal": "#111111",
    "coral": "#C94F45",
    "mustard": "#B8A25A",
    "sage": "#71817C",
    "ink": "#090909",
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
_BENCHMARK_ACCOUNT_NAME = "心上解忧铺减脂观"
_AUDIO_PURPOSE = "health-card-episode-render"
_AUDIO_RECEIPT_FIELDS = frozenset(
    {
        "schema",
        "asset_kind",
        "expected_sha256",
        "rights_basis",
        "provenance_id",
        "benchmark_source",
        "allowed_purpose",
        "approval_status",
        "approved_by",
    }
)
_AUDIO_RIGHTS_BASES = frozenset({"original_creation", "licensed_library"})
_QUARANTINE_COMPONENTS = frozenset(
    {
        "benchmark",
        "reference",
        "references",
        "benchmark-assets",
        "benchmark_assets",
        "benchmark-quarantine",
        "benchmark_quarantine",
        "reference-assets",
        "reference_assets",
        "reference-quarantine",
        "reference_quarantine",
        "基准",
        "参考",
        "隔离",
    }
)


class CardRenderError(ValueError):
    """Raised when a brief, style, output, or media declaration is unsafe."""


@dataclass(frozen=True, slots=True)
class CardStyle:
    brand_name: str
    palette: Mapping[str, str]
    accent_cycle: tuple[str, ...]
    texture_seed: int
    texture_density: int
    layout_kind: str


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
    sha256: str | None
    duration_seconds: float | None
    receipt_sha256: str | None
    rights_basis: str | None
    provenance_id: str | None
    benchmark_source: bool | None
    allowed_purpose: str | None
    approved_by: str | None


@dataclass(frozen=True, slots=True)
class AudioPlan:
    mode: str
    voice: AudioAssetPlan
    bgm: AudioAssetPlan
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DraftReceipt:
    path: Path
    sha256: str
    bytes: int
    width: int
    height: int
    duration_seconds: float
    fps: float
    video_codec: str | None
    has_audio: bool


@dataclass(frozen=True, slots=True)
class AssemblyResult:
    audio: AudioPlan
    draft: DraftReceipt


@dataclass(frozen=True, slots=True)
class _ApprovedAudioReceipt:
    asset_kind: str
    expected_sha256: str
    rights_basis: str
    provenance_id: str
    benchmark_source: bool
    allowed_purpose: str
    approved_by: str
    receipt_sha256: str


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _require_approved_brief(brief: RewriteBrief) -> RewriteBrief:
    try:
        return verify_approved_rewrite_brief(brief).brief
    except RewriteValidationError as error:
        raise CardRenderError(str(error)) from None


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
    schema = payload["schema"]
    if schema not in {
        "original-health-card-style-v1",
        "benchmark-adjacent-editorial-style-v2",
    }:
        raise CardRenderError("原创卡片样式schema无效")
    expected_brand = (
        "生活节奏看得见"
        if schema == "original-health-card-style-v1"
        else "体重节奏研究所"
    )
    if payload["brand_name"] != expected_brand:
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
    expected_palette = (
        ORIGINAL_PALETTE
        if schema == "original-health-card-style-v1"
        else EDITORIAL_PALETTE
    )
    if palette != expected_palette:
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
        or texture["kind"]
        != (
            "generated-speckle-v1"
            if schema == "original-health-card-style-v1"
            else "generated-paper-grain-v2"
        )
        or isinstance(texture["seed"], bool)
        or not isinstance(texture["seed"], int)
        or isinstance(texture["density"], bool)
        or not isinstance(texture["density"], int)
        or not 0 <= texture["density"] <= 2000
    ):
        raise CardRenderError("生成纹理配置无效")
    layout_kind = (
        "orbit-ribbon-v1"
        if schema == "original-health-card-style-v1"
        else "editorial-band-diagram-v2"
    )
    if payload["geometry"] != {"kind": layout_kind}:
        raise CardRenderError("原创几何配置无效")
    return CardStyle(
        brand_name=payload["brand_name"],
        palette=MappingProxyType(palette),
        accent_cycle=tuple(accent_cycle),
        texture_seed=texture["seed"],
        texture_density=texture["density"],
        layout_kind=layout_kind,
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
    texture_colors = (
        ("#D5D5D0", "#F8F8F4", "#C7C7C2")
        if style.layout_kind == "editorial-band-diagram-v2"
        else ("#E8D9BE", "#FAF1DF", "#D9CBAF")
    )
    for _ in range(style.texture_density):
        x = random_source.randrange(CANVAS_SIZE[0])
        y = random_source.randrange(CANVAS_SIZE[1])
        radius = 1 if random_source.random() < 0.88 else 2
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=random_source.choice(texture_colors),
        )
    if style.layout_kind == "editorial-band-diagram-v2":
        draw.rectangle((0, 72, 1080, 205), fill=style.palette["deep_teal"])
        return
    accent = style.palette[style.accent_cycle[(sequence - 1) % len(style.accent_cycle)]]
    draw.rounded_rectangle((-90, 1260, 290, 2020), radius=190, fill=accent)
    draw.arc((710, -170, 1210, 330), 12, 228, fill=style.palette["deep_teal"], width=22)
    draw.ellipse((860, 1450, 1005, 1595), outline=accent, width=18)
    draw.line((780, 1640, 1000, 1640), fill=style.palette["deep_teal"], width=8)


def _draw_editorial_diagram(
    draw: ImageDraw.ImageDraw, style: CardStyle, sequence: int
) -> None:
    """Draw a deterministic original micro-diagram without external assets."""
    accent = style.palette[style.accent_cycle[(sequence - 1) % len(style.accent_cycle)]]
    ink = style.palette["deep_teal"]
    center_x, center_y = 540, 490
    draw.rounded_rectangle((400, 330, 680, 610), radius=28, fill="#FAFAF7", outline=ink, width=5)
    if sequence % 3 == 1:
        draw.line((455, 540, 625, 540), fill=ink, width=8)
        for index, height in enumerate((60, 105, 78, 135)):
            x = 465 + index * 42
            draw.rounded_rectangle((x, 540 - height, x + 25, 540), radius=8, fill=accent)
        draw.line((465, 505, 600, 400), fill=ink, width=7)
    elif sequence % 3 == 2:
        draw.ellipse((455, 395, 625, 565), outline=ink, width=8)
        draw.arc((475, 415, 605, 545), 210, 505, fill=accent, width=25)
        draw.line((540, 480, 595, 435), fill=ink, width=8)
    else:
        draw.line((450, 470, 630, 470), fill=ink, width=8)
        draw.line((540, 390, 540, 550), fill=ink, width=8)
        draw.ellipse((420, 430, 500, 510), fill=accent, outline=ink, width=5)
        draw.ellipse((580, 430, 660, 510), fill="#FAFAF7", outline=ink, width=5)
    draw.ellipse((center_x - 9, center_y - 9, center_x + 9, center_y + 9), fill=ink)


def _render_editorial_card(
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
    sections = ("体重趋势", "饮食线索", "生活节奏", "风险提醒")
    for index, label in enumerate(sections):
        left = 90 + index * 225
        text_boxes[f"section_{index}"] = _draw_fitted_text(
            draw, label, (left, 105, left + 200, 165),
            font_name="MicrosoftYaHeiNormal.ttc", max_size=28, min_size=22,
            fill="#F4F4F0", spacing=4,
        )
        if index < 3:
            draw.line((left + 212, 108, left + 212, 162), fill="#8A8A86", width=3)
    _draw_editorial_diagram(draw, style, sequence)
    text_boxes["claim"] = _draw_fitted_text(
        draw, card.claim, (90, 670, 990, 1050),
        font_name="MicrosoftYaHeiBold.ttc", max_size=82, min_size=44,
        fill=style.palette["ink"], spacing=26,
    )
    text_boxes["english_label"] = _draw_fitted_text(
        draw, "WEIGHT TREND NOTE", (180, 1060, 900, 1135),
        font_name="BeVietnamPro-Bold.ttf", max_size=32, min_size=24,
        fill="#60605D", spacing=6,
    )
    text_boxes["brand"] = _draw_fitted_text(
        draw, style.brand_name, (220, 1300, 860, 1385),
        font_name="MicrosoftYaHeiBold.ttc", max_size=34, min_size=27,
        fill=style.palette["deep_teal"], spacing=6,
    )
    text_boxes["note"] = _draw_fitted_text(
        draw, "看长期变化，不被单次数字带走", (155, 1400, 925, 1490),
        font_name="MicrosoftYaHeiNormal.ttc", max_size=29, min_size=23,
        fill=style.palette["ink"], spacing=6,
    )
    evidence = brief.evidence[card.evidence_index]
    text_boxes["source"] = _draw_fitted_text(
        draw, f"证据核验 · {evidence.publisher}", (160, 1630, 920, 1710),
        font_name="MicrosoftYaHeiNormal.ttc", max_size=25, min_size=20,
        fill="#4B4B48", spacing=6,
    )
    text_boxes["sequence"] = _draw_fitted_text(
        draw, f"{sequence:02d} / {len(brief.cards):02d}", (400, 1715, 680, 1765),
        font_name="BeVietnamPro-Bold.ttf", max_size=27, min_size=22,
        fill=style.palette["deep_teal"], spacing=4,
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
        path=output_path, sequence=sequence, claim=card.claim, accent=accent,
        text_boxes=MappingProxyType(text_boxes), sha256=_sha256(output_path),
    )


def _render_one_card(
    brief: RewriteBrief,
    output_path: Path,
    style: CardStyle,
    sequence: int,
) -> RenderedCard:
    if style.layout_kind == "editorial-band-diagram-v2":
        return _render_editorial_card(brief, output_path, style, sequence)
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
    brief = _require_approved_brief(brief)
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
    brief = _require_approved_brief(brief)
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


def _empty_audio_asset(kind: str, status: str = "not_requested") -> AudioAssetPlan:
    return AudioAssetPlan(
        kind=kind,
        path=None,
        filename=None,
        status=status,
        sha256=None,
        duration_seconds=None,
        receipt_sha256=None,
        rights_basis=None,
        provenance_id=None,
        benchmark_source=None,
        allowed_purpose=None,
        approved_by=None,
    )


def _path_is_quarantined(path: Path) -> bool:
    for component in path.resolve(strict=False).parts:
        normalized = component.strip().casefold()
        if normalized in _QUARANTINE_COMPONENTS or normalized.endswith("-quarantine"):
            return True
    return False


def _load_audio_receipt(path: str | Path, kind: str) -> _ApprovedAudioReceipt:
    receipt_path = Path(path)
    try:
        raw = receipt_path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CardRenderError(f"{kind}缺少可读取的批准资产回执") from exc
    if not isinstance(payload, dict) or set(payload) != _AUDIO_RECEIPT_FIELDS:
        raise CardRenderError(f"{kind}批准资产回执字段不完整")
    if (
        payload["schema"] != "approved-audio-asset-v1"
        or payload["asset_kind"] != kind
        or not _is_sha256(payload["expected_sha256"])
        or payload["rights_basis"] not in _AUDIO_RIGHTS_BASES
        or not isinstance(payload["provenance_id"], str)
        or not payload["provenance_id"].strip()
        or payload["benchmark_source"] is not False
        or payload["allowed_purpose"] != _AUDIO_PURPOSE
        or payload["approval_status"] != "approved"
        or not isinstance(payload["approved_by"], str)
        or not payload["approved_by"].strip()
    ):
        raise CardRenderError(f"{kind}批准资产回执未通过来源与用途校验")
    return _ApprovedAudioReceipt(
        asset_kind=kind,
        expected_sha256=payload["expected_sha256"],
        rights_basis=payload["rights_basis"],
        provenance_id=payload["provenance_id"].strip(),
        benchmark_source=False,
        allowed_purpose=_AUDIO_PURPOSE,
        approved_by=payload["approved_by"].strip(),
        receipt_sha256=hashlib.sha256(raw).hexdigest(),
    )


def _unavailable_audio_asset(
    kind: str, filename: str, receipt: _ApprovedAudioReceipt
) -> AudioAssetPlan:
    return AudioAssetPlan(
        kind=kind,
        path=None,
        filename=filename,
        status="unavailable",
        sha256=None,
        duration_seconds=None,
        receipt_sha256=receipt.receipt_sha256,
        rights_basis=receipt.rights_basis,
        provenance_id=receipt.provenance_id,
        benchmark_source=receipt.benchmark_source,
        allowed_purpose=receipt.allowed_purpose,
        approved_by=receipt.approved_by,
    )


def _probe_audio(
    kind: str,
    path: str | Path | None,
    receipt_path: str | Path | None,
    staging_dir: Path,
) -> AudioAssetPlan:
    if path is None:
        if receipt_path is not None:
            raise CardRenderError(f"{kind}未提供文件时不得提供资产回执")
        return _empty_audio_asset(kind)
    if receipt_path is None:
        raise CardRenderError(f"{kind}缺少批准资产回执")
    candidate = Path(path)
    if _path_is_quarantined(candidate):
        raise CardRenderError(f"{kind}位于基准或参考资产隔离路径")
    receipt = _load_audio_receipt(receipt_path, kind)
    if not candidate.is_file():
        return _unavailable_audio_asset(kind, candidate.name, receipt)

    staging_dir.mkdir(parents=True, exist_ok=True)
    staged = (
        staging_dir / f"{kind}-{receipt.expected_sha256[:12]}{candidate.suffix.lower()}"
    )
    digest = hashlib.sha256()
    try:
        with candidate.open("rb") as source, staged.open("xb") as destination:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
                destination.write(chunk)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        raise CardRenderError(f"{kind}无法复制到私有暂存区") from exc
    staged_sha256 = digest.hexdigest()
    if staged_sha256 != receipt.expected_sha256:
        staged.unlink(missing_ok=True)
        raise CardRenderError(f"{kind}资产哈希与批准回执不匹配")
    try:
        from moviepy import AudioFileClip

        with AudioFileClip(str(staged)) as clip:
            duration = round(float(clip.duration), 3)
        if duration <= 0:
            raise ValueError("empty audio")
    except Exception:
        staged.unlink(missing_ok=True)
        return _unavailable_audio_asset(kind, candidate.name, receipt)
    return AudioAssetPlan(
        kind=kind,
        path=staged.resolve(),
        filename=candidate.name,
        status="ready",
        sha256=staged_sha256,
        duration_seconds=duration,
        receipt_sha256=receipt.receipt_sha256,
        rights_basis=receipt.rights_basis,
        provenance_id=receipt.provenance_id,
        benchmark_source=receipt.benchmark_source,
        allowed_purpose=receipt.allowed_purpose,
        approved_by=receipt.approved_by,
    )


def plan_audio(
    *,
    voice_path: str | Path | None = None,
    voice_receipt: str | Path | None = None,
    bgm_path: str | Path | None = None,
    bgm_receipt: str | Path | None = None,
    staging_dir: str | Path | None = None,
) -> AudioPlan:
    """Verify, byte-bind, and stage approved optional audio inputs."""
    if (voice_path is not None or bgm_path is not None) and staging_dir is None:
        raise CardRenderError("使用音频时必须提供私有暂存目录")
    private_audio = Path(staging_dir) if staging_dir is not None else Path(".")
    voice = _probe_audio("voice", voice_path, voice_receipt, private_audio)
    bgm = _probe_audio("bgm", bgm_path, bgm_receipt, private_audio)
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


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CardRenderError(f"{label}必须是有限数字")
    result = float(value)
    if not math.isfinite(result):
        raise CardRenderError(f"{label}必须是有限数字")
    return result


def validate_episode_inputs(
    rendered_cards: tuple[RenderedCard, ...],
    timing_plan: Mapping[str, object],
    audio: AudioPlan,
) -> str:
    """Validate all assembly inputs and return an immutability fingerprint."""
    if not isinstance(rendered_cards, tuple) or not 6 <= len(rendered_cards) <= 10:
        raise CardRenderError("合成卡片数量必须在6到10之间")
    if (
        not isinstance(timing_plan, Mapping)
        or timing_plan.get("schema") != "benchmark-card-timing-v1"
    ):
        raise CardRenderError("时间表schema无效")
    if not isinstance(audio, AudioPlan):
        raise CardRenderError("音频计划无效")

    total = _finite_number(timing_plan.get("total_duration_seconds"), "时间表总时长")
    if not 35 <= total <= 70:
        raise CardRenderError("时间表总时长必须在35到70秒之间")
    timing_cards = timing_plan.get("cards")
    if not isinstance(timing_cards, list) or len(timing_cards) != len(rendered_cards):
        raise CardRenderError("时间表与卡片数量不一致")

    fingerprint_cards: list[dict[str, object]] = []
    previous_end = 0.0
    timing_fields = {
        "sequence",
        "file",
        "start_seconds",
        "end_seconds",
        "duration_seconds",
        "transition",
    }
    for sequence, (rendered, timing) in enumerate(
        zip(rendered_cards, timing_cards, strict=True), start=1
    ):
        if not isinstance(rendered, RenderedCard) or rendered.sequence != sequence:
            raise CardRenderError("合成卡片顺序无效")
        if (
            rendered.path.name != f"card-{sequence:02d}.png"
            or not rendered.path.is_file()
        ):
            raise CardRenderError("合成卡片文件顺序或路径无效")
        actual_sha256 = _sha256(rendered.path)
        if actual_sha256 != rendered.sha256:
            raise CardRenderError("合成卡片哈希与渲染回执不匹配")
        try:
            with Image.open(rendered.path) as image:
                dimensions = image.size
                image.verify()
        except (OSError, ValueError) as exc:
            raise CardRenderError("合成卡片不是有效图片") from exc
        if dimensions != CANVAS_SIZE:
            raise CardRenderError("合成卡片尺寸必须为1080x1920")
        if not isinstance(timing, Mapping) or set(timing) != timing_fields:
            raise CardRenderError("单卡时间表字段无效")
        if (
            timing["sequence"] != sequence
            or timing["file"] != f"cards/{rendered.path.name}"
        ):
            raise CardRenderError("时间表卡片顺序或文件绑定无效")
        start = _finite_number(timing["start_seconds"], "卡片开始时间")
        end = _finite_number(timing["end_seconds"], "卡片结束时间")
        duration = _finite_number(timing["duration_seconds"], "卡片时长")
        if duration <= 0 or end <= start:
            raise CardRenderError("卡片时长必须为正数")
        if abs(start - previous_end) > 0.001:
            raise CardRenderError("卡片时间必须连续")
        if abs((end - start) - duration) > 0.001:
            raise CardRenderError("卡片时长与边界不一致")
        if timing["transition"] not in ALLOWED_TRANSITIONS:
            raise CardRenderError("时间表包含未允许的转场")
        previous_end = end
        fingerprint_cards.append(
            {
                "sequence": sequence,
                "path": str(rendered.path.resolve()),
                "sha256": actual_sha256,
                "timing": dict(timing),
            }
        )
    if abs(previous_end - total) > 0.001:
        raise CardRenderError("时间表末尾与总时长不一致")

    fingerprint_audio: list[dict[str, object]] = []
    for asset in (audio.voice, audio.bgm):
        if asset.status == "ready":
            if asset.path is None or asset.sha256 is None or not asset.path.is_file():
                raise CardRenderError(f"{asset.kind}暂存资产缺失")
            if _sha256(asset.path) != asset.sha256:
                raise CardRenderError(f"{asset.kind}暂存资产哈希不匹配")
            if (
                asset.benchmark_source is not False
                or asset.allowed_purpose != _AUDIO_PURPOSE
                or asset.receipt_sha256 is None
            ):
                raise CardRenderError(f"{asset.kind}资产来源证明无效")
        fingerprint_audio.append(
            {
                "kind": asset.kind,
                "status": asset.status,
                "path": None if asset.path is None else str(asset.path.resolve()),
                "sha256": asset.sha256,
                "receipt_sha256": asset.receipt_sha256,
            }
        )
    payload = {
        "cards": fingerprint_cards,
        "total": total,
        "audio": fingerprint_audio,
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def verify_draft(
    path: str | Path, *, expected_duration: float, expected_fps: int
) -> DraftReceipt:
    """Probe and byte-bind an encoded MP4 before it can be published."""
    draft = Path(path)
    if not draft.is_file() or draft.stat().st_size <= 0:
        raise CardRenderError("draft.mp4缺失或为空")
    duration_contract = _finite_number(expected_duration, "预期成片时长")
    if not 35 <= duration_contract <= 70:
        raise CardRenderError("预期成片时长必须在35到70秒之间")
    if (
        isinstance(expected_fps, bool)
        or not isinstance(expected_fps, int)
        or not 1 <= expected_fps <= 60
    ):
        raise CardRenderError("预期fps必须在1到60之间")

    from app.services import video

    try:
        clip = video._open_video_clip_quietly(str(draft), audio=False)
        try:
            width, height = (int(value) for value in clip.size)
            duration = float(clip.duration)
            fps = float(clip.fps)
            infos = getattr(getattr(clip, "reader", None), "infos", {}) or {}
            codec = infos.get("video_codec_name")
            has_audio = infos.get("audio_found") is True
            if not isinstance(codec, str) or not codec.strip():
                codec = None
        finally:
            video.close_clip(clip)
    except Exception as exc:
        raise CardRenderError("draft.mp4无法通过视频探测") from exc
    if (width, height) != CANVAS_SIZE:
        raise CardRenderError("draft.mp4分辨率不是1080x1920")
    if not math.isfinite(duration) or not 35 <= duration <= 70:
        raise CardRenderError("draft.mp4实际时长必须在35到70秒之间")
    duration_tolerance = max(0.1, 1 / expected_fps + 0.05)
    if abs(duration - duration_contract) > duration_tolerance:
        raise CardRenderError("draft.mp4实际时长超出合同容差")
    if not math.isfinite(fps) or abs(fps - expected_fps) > 0.01:
        raise CardRenderError("draft.mp4实际fps与请求不一致")
    return DraftReceipt(
        path=draft,
        sha256=_sha256(draft),
        bytes=draft.stat().st_size,
        width=width,
        height=height,
        duration_seconds=round(duration, 3),
        fps=round(fps, 3),
        video_codec=codec,
        has_audio=has_audio,
    )


def _encode_episode_attempt(
    rendered_cards: tuple[RenderedCard, ...],
    timing_plan: Mapping[str, object],
    output: Path,
    audio: AudioPlan,
    mode: str,
    fps: int,
) -> None:
    from moviepy import (
        AudioFileClip,
        CompositeAudioClip,
        ImageClip,
        afx,
        concatenate_videoclips,
    )

    from app.services import video
    from app.services.utils import video_effects

    with ExitStack() as stack:
        clips = []
        for rendered, timing in zip(rendered_cards, timing_plan["cards"], strict=True):
            transition = timing["transition"]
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

        voice_clip = None
        if mode in {"voice_and_bgm", "voice_only"}:
            if audio.voice.path is None:
                raise CardRenderError("voice暂存资产缺失")
            voice_clip = stack.enter_context(AudioFileClip(str(audio.voice.path)))
        bgm_clip = None
        if mode in {"voice_and_bgm", "bgm_only"}:
            if audio.bgm.path is None:
                raise CardRenderError("bgm暂存资产缺失")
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


def _mark_audio_failure(audio: AudioPlan, failed_kind: str) -> AudioPlan:
    if failed_kind == "bgm":
        bgm = replace(audio.bgm, status="runtime_failed")
        next_mode = "voice_only" if audio.voice.status == "ready" else "silent"
        warning = (
            "bgm_runtime_failure_fallback_to_voice_only"
            if next_mode == "voice_only"
            else "bgm_runtime_failure_fallback_to_silent"
        )
        return AudioPlan(next_mode, audio.voice, bgm, (*audio.warnings, warning))
    voice = replace(audio.voice, status="runtime_failed")
    return AudioPlan(
        "silent",
        voice,
        audio.bgm,
        (*audio.warnings, "voice_runtime_failure_fallback_to_silent"),
    )


def assemble_episode(
    rendered_cards: tuple[RenderedCard, ...],
    timing_plan: Mapping[str, object],
    output_path: str | Path,
    audio: AudioPlan,
    *,
    fps: int = 24,
) -> AssemblyResult:
    """Encode with verified inputs and shed failing audio layers safely."""
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 60:
        raise CardRenderError("fps必须在1到60之间")
    input_fingerprint = validate_episode_inputs(rendered_cards, timing_plan, audio)
    output = Path(output_path)
    if output.exists():
        raise CardRenderError("draft.mp4目标已存在")
    output.parent.mkdir(parents=True, exist_ok=True)

    effective_audio = audio
    attempt = 0
    while True:
        attempt += 1
        attempt_output = output.with_name(f".{output.stem}.attempt-{attempt}.mp4")
        attempt_output.unlink(missing_ok=True)
        try:
            _encode_episode_attempt(
                rendered_cards,
                timing_plan,
                attempt_output,
                audio,
                effective_audio.mode,
                fps,
            )
            attempt_receipt = verify_draft(
                attempt_output,
                expected_duration=float(timing_plan["total_duration_seconds"]),
                expected_fps=fps,
            )
            if attempt_receipt.has_audio is not (effective_audio.mode != "silent"):
                raise CardRenderError("draft.mp4音轨状态与实际音频模式不一致")
            if (
                validate_episode_inputs(rendered_cards, timing_plan, audio)
                != input_fingerprint
            ):
                raise CardRenderError("合成输入在编码期间发生变化")
        except Exception as exc:
            attempt_output.unlink(missing_ok=True)
            if (
                validate_episode_inputs(rendered_cards, timing_plan, audio)
                != input_fingerprint
            ):
                raise CardRenderError("合成输入在编码期间发生变化") from exc
            if effective_audio.mode in {"voice_and_bgm", "bgm_only"}:
                effective_audio = _mark_audio_failure(effective_audio, "bgm")
                continue
            if effective_audio.mode == "voice_only":
                effective_audio = _mark_audio_failure(effective_audio, "voice")
                continue
            raise CardRenderError("静音成片编码或验证失败") from exc
        os.replace(attempt_output, output)
        draft_receipt = verify_draft(
            output,
            expected_duration=float(timing_plan["total_duration_seconds"]),
            expected_fps=fps,
        )
        return AssemblyResult(effective_audio, draft_receipt)


def audio_plan_to_dict(audio: AudioPlan) -> dict[str, object]:
    def asset(value: AudioAssetPlan) -> dict[str, object]:
        return {
            "asset_kind": value.kind,
            "status": value.status,
            "filename": value.filename,
            "sha256": value.sha256,
            "duration_seconds": value.duration_seconds,
            "receipt_sha256": value.receipt_sha256,
            "rights_basis": value.rights_basis,
            "provenance_id": value.provenance_id,
            "benchmark_source": value.benchmark_source,
            "allowed_purpose": value.allowed_purpose,
            "approved_by": value.approved_by,
        }

    return {
        "mode": audio.mode,
        "voice": asset(audio.voice),
        "bgm": asset(audio.bgm),
        "warnings": list(audio.warnings),
    }


def draft_receipt_to_dict(draft: DraftReceipt) -> dict[str, object]:
    return {
        "file": draft.path.name,
        "sha256": draft.sha256,
        "bytes": draft.bytes,
        "width": draft.width,
        "height": draft.height,
        "duration_seconds": draft.duration_seconds,
        "fps": draft.fps,
        "video_codec": draft.video_codec,
        "has_audio": draft.has_audio,
    }
