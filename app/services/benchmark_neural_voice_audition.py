from __future__ import annotations

from dataclasses import dataclass
import copy
import math
from pathlib import Path
import re
from typing import Mapping, Sequence


class NeuralVoiceAuditionError(ValueError):
    pass


@dataclass(frozen=True)
class DeliverySection:
    section_id: str
    cues: tuple[dict[str, object], ...]
    rate_percent: int
    pitch_hz: int
    pause_after_seconds: float


@dataclass(frozen=True)
class LocalCue:
    text: str
    start_seconds: float
    end_seconds: float


@dataclass(frozen=True)
class RenderedSection:
    section_id: str
    duration_seconds: float
    pause_after_seconds: float
    cues: tuple[LocalCue, ...]


@dataclass(frozen=True)
class TimelineCue:
    text: str
    start_seconds: float
    end_seconds: float


@dataclass(frozen=True)
class ComposedTimeline:
    cues: tuple[TimelineCue, ...]
    duration_seconds: float


_DELIVERY_PLAN = (
    ("hook", (1, 2), 4, -1, 0.32),
    ("reframe", (3,), -2, -1, 0.45),
    ("causes", (4, 5, 6), 3, -1, 0.38),
    ("action", (7,), -5, -2, 0.50),
    ("observe", (8, 9), 0, -1, 0.42),
    ("conclusion", (10,), -7, -2, 0.55),
)


def build_delivery_sections(
    approved_cues: Sequence[Mapping[str, object]],
    storyboard: Mapping[str, object],
) -> tuple[DeliverySection, ...]:
    by_sequence: dict[int, Mapping[str, object]] = {}
    for cue in approved_cues:
        sequence = cue.get("sequence")
        text = cue.get("text")
        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence <= 0
            or not isinstance(text, str)
            or not text.strip()
            or sequence in by_sequence
        ):
            raise NeuralVoiceAuditionError("approved transcript cue is invalid")
        by_sequence[sequence] = cue
    expected_sequences = list(range(1, len(approved_cues) + 1))
    if sorted(by_sequence) != expected_sequences:
        raise NeuralVoiceAuditionError("approved transcript cues must be contiguous")

    sections: list[DeliverySection] = []
    delivered_sequences: list[int] = []
    for section_id, sequences, rate, pitch, pause in _DELIVERY_PLAN:
        section_cues = tuple(
            {
                "sequence": sequence,
                "text": str(by_sequence[sequence]["text"]),
                "source": "approved_transcript",
            }
            for sequence in sequences
        )
        delivered_sequences.extend(sequences)
        sections.append(
            DeliverySection(
                section_id=section_id,
                cues=section_cues,
                rate_percent=rate,
                pitch_hz=pitch,
                pause_after_seconds=pause,
            )
        )
    if delivered_sequences != expected_sequences:
        raise NeuralVoiceAuditionError("delivery plan does not cover the transcript once")

    safety_footer = storyboard.get("safety_footer")
    if not isinstance(safety_footer, str) or not safety_footer.strip():
        raise NeuralVoiceAuditionError("storyboard safety footer is missing")
    safety_lines = storyboard.get("safety_footer_lines")
    if (
        not isinstance(safety_lines, list)
        or len(safety_lines) != 2
        or any(not isinstance(line, str) or not line.strip() for line in safety_lines)
        or "".join(safety_lines) != safety_footer
    ):
        raise NeuralVoiceAuditionError("storyboard safety footer lines are invalid")
    sections.append(
        DeliverySection(
            section_id="safety",
            cues=tuple(
                {
                    "sequence": len(approved_cues) + index,
                    "text": line,
                    "source": "approved_storyboard_safety_footer",
                }
                for index, line in enumerate(safety_lines, start=1)
            ),
            rate_percent=-12,
            pitch_hz=-2,
            pause_after_seconds=0.80,
        )
    )
    return tuple(sections)


def build_delivery_text(section: DeliverySection) -> str:
    if not section.cues:
        raise NeuralVoiceAuditionError("delivery section has no cues")
    parts: list[str] = []
    for index, cue in enumerate(section.cues):
        text = cue.get("text")
        if not isinstance(text, str) or not text.strip():
            raise NeuralVoiceAuditionError("delivery cue text is invalid")
        words = text.strip().rstrip("。！？!?；;，,")
        punctuation = "？" if section.section_id == "hook" and index == 0 else "。"
        parts.append(words + punctuation)
    return "".join(parts)


_SRT_BLOCK = re.compile(
    r"(?:^|\n)\s*\d+\s*\n"
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*"
    r"(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*\n"
    r"(?P<text>.*?)(?=\n\s*\n|\Z)",
    flags=re.DOTALL,
)


def _parse_srt_timestamp(value: str) -> float:
    hours, minutes, seconds = value.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _normalized_spoken_text(value: str) -> str:
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def parse_edge_srt(
    srt_text: str,
    approved_texts: Sequence[str],
) -> tuple[LocalCue, ...]:
    matches = list(_SRT_BLOCK.finditer(srt_text.replace("\r\n", "\n").strip()))
    if len(matches) != len(approved_texts):
        raise NeuralVoiceAuditionError("provider subtitle count does not match approved cues")
    local_cues: list[LocalCue] = []
    previous_end = 0.0
    for match, approved_text in zip(matches, approved_texts):
        provider_text = " ".join(match.group("text").split())
        if (
            not isinstance(approved_text, str)
            or not approved_text.strip()
            or _normalized_spoken_text(provider_text)
            != _normalized_spoken_text(approved_text)
        ):
            raise NeuralVoiceAuditionError("provider subtitle does not match approved cue")
        start = _parse_srt_timestamp(match.group("start"))
        end = _parse_srt_timestamp(match.group("end"))
        if start < 0 or end <= start or start + 0.08 < previous_end:
            raise NeuralVoiceAuditionError("provider subtitle timing is invalid")
        local_cues.append(LocalCue(approved_text, round(start, 3), round(end, 3)))
        previous_end = end
    return tuple(local_cues)


def _format_srt_timestamp(value: float) -> str:
    total_milliseconds = round(value * 1000)
    hours, remainder = divmod(total_milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def write_timeline_srt(
    path: str | Path,
    cues: Sequence[TimelineCue],
    *,
    duration_seconds: float,
) -> None:
    if (
        not cues
        or not math.isfinite(duration_seconds)
        or not 35 <= duration_seconds <= 70
    ):
        raise NeuralVoiceAuditionError("subtitle timeline request is invalid")
    previous_end = 0.0
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        if (
            not cue.text.strip()
            or cue.start_seconds < 0
            or cue.end_seconds <= cue.start_seconds
            or cue.end_seconds > duration_seconds
            or cue.start_seconds + 0.08 < previous_end
        ):
            raise NeuralVoiceAuditionError("subtitle timeline cue is invalid")
        blocks.append(
            f"{index}\n"
            f"{_format_srt_timestamp(cue.start_seconds)} --> "
            f"{_format_srt_timestamp(cue.end_seconds)}\n"
            f"{cue.text}\n"
        )
        previous_end = cue.end_seconds
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(blocks), encoding="utf-8")


def compose_timeline(
    rendered_sections: Sequence[RenderedSection],
    *,
    leading_silence_seconds: float,
) -> ComposedTimeline:
    if (
        not rendered_sections
        or not math.isfinite(leading_silence_seconds)
        or leading_silence_seconds < 0
    ):
        raise NeuralVoiceAuditionError("timeline request is invalid")
    offset = float(leading_silence_seconds)
    timeline_cues: list[TimelineCue] = []
    for section in rendered_sections:
        if (
            not math.isfinite(section.duration_seconds)
            or section.duration_seconds <= 0
            or not math.isfinite(section.pause_after_seconds)
            or section.pause_after_seconds < 0
        ):
            raise NeuralVoiceAuditionError("rendered section timing is invalid")
        for cue in section.cues:
            if (
                not cue.text.strip()
                or not 0 <= cue.start_seconds < cue.end_seconds <= section.duration_seconds
            ):
                raise NeuralVoiceAuditionError("rendered cue timing is invalid")
            timeline_cues.append(
                TimelineCue(
                    text=cue.text,
                    start_seconds=round(offset + cue.start_seconds, 3),
                    end_seconds=round(offset + cue.end_seconds, 3),
                )
            )
        offset += section.duration_seconds + section.pause_after_seconds
    return ComposedTimeline(tuple(timeline_cues), round(offset, 3))


def retime_storyboard(
    storyboard: Mapping[str, object],
    cues: Sequence[TimelineCue],
    *,
    duration_seconds: float,
) -> dict[str, object]:
    if (
        len(cues) < 11
        or not math.isfinite(duration_seconds)
        or not 35 <= duration_seconds <= 70
        or cues[-1].end_seconds > duration_seconds
    ):
        raise NeuralVoiceAuditionError("retimed storyboard request is invalid")
    retimed = copy.deepcopy(dict(storyboard))
    phases = retimed.get("phases")
    if not isinstance(phases, list) or len(phases) != 6:
        raise NeuralVoiceAuditionError("storyboard phase contract is invalid")
    phase_end_cue_indexes = (0, 2, 3, 5, 8)
    boundaries = [0.0]
    boundaries.extend(cues[index].end_seconds for index in phase_end_cue_indexes)
    boundaries.append(float(duration_seconds))
    for index, phase in enumerate(phases):
        if not isinstance(phase, dict):
            raise NeuralVoiceAuditionError("storyboard phase is invalid")
        phase["start_seconds"] = round(boundaries[index], 3)
        phase["end_seconds"] = round(boundaries[index + 1], 3)
    retimed["duration_seconds"] = round(float(duration_seconds), 3)
    return retimed
