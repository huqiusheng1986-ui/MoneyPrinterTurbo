"""Validate the human-facing, identity-free Qwen3 round-two review packet.

This module intentionally verifies file provenance and presentation boundaries
only.  It never attempts to infer subjective voice quality from audio metrics.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping

from app.services.qwen3_round2_audition import (
    _probe_audio,
    _relative_child,
    protected_sample_binding,
    sha256_file,
    validate_audition_pack,
)


REVIEW_SCHEMA = "qwen3-tts-round2-blind-review-v1"
REVIEW_RECEIPT = "blind-review-receipt-v1.json"
PLAYLIST = "blind-playback-order-v1.m3u"
SCORECARD = "blind-scorecard-v1.md"
BLIND_LABELS = ["试听 01", "试听 02", "试听 03"]
IDENTITY_TERMS = ("qwen", "customvoice", "voicedesign", "uncle_fu", "speaker")
LOUDNORM_JSON_RE = re.compile(r"\{\s*\"input_i\"\s*:.*?\}", re.DOTALL)


class Qwen3Round2ReviewError(ValueError):
    """The human-facing blind-review packet is incomplete or leaks identity."""


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Qwen3Round2ReviewError(f"cannot read review JSON: {path}") from exc
    if not isinstance(value, dict):
        raise Qwen3Round2ReviewError("review receipt must be a JSON object")
    return value


def _load_public_text(root: Path, filename: str) -> str:
    try:
        return (root / filename).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise Qwen3Round2ReviewError(f"cannot read public review file: {filename}") from exc


def _playlist_entries(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _must_not_leak_identity(text: str, filename: str) -> None:
    folded = text.casefold()
    if any(term in folded for term in IDENTITY_TERMS):
        raise Qwen3Round2ReviewError(f"{filename} leaks an engine, model, or speaker identity")


def _measure_wav_loudness(path: Path) -> tuple[float, float]:
    command = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        str(path),
        "-af",
        "loudnorm=I=-19:TP=-2:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement failed")
    match = LOUDNORM_JSON_RE.search(completed.stdout + completed.stderr)
    if match is None:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was incomplete")
    try:
        measured = json.loads(match.group(0))
        loudness = float(measured["input_i"])
        true_peak = float(measured["input_tp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was invalid") from exc
    if not math.isfinite(loudness) or not math.isfinite(true_peak):
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was non-finite")
    return loudness, true_peak


def validate_blind_review_packet(
    package_root: str | Path, *, project_root: str | Path | None = None
) -> dict[str, object]:
    """Validate public review materials against the immutable audition manifest."""
    root = Path(package_root).resolve(strict=True)
    project = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[2]
    audition_receipt = validate_audition_pack(root, project_root=project)
    manifest = _load_json(root / "manifest-v1.json")
    receipt = _load_json(root / REVIEW_RECEIPT)
    if receipt.get("schema") != REVIEW_SCHEMA or receipt.get("status") != "ready_for_manual_blind_listening":
        raise Qwen3Round2ReviewError("review receipt schema or status is invalid")
    disclosure = manifest.get("disclosure")
    if receipt.get("disclosure") != disclosure or not isinstance(disclosure, Mapping):
        raise Qwen3Round2ReviewError("review receipt AI disclosure is invalid")
    anonymous_method = receipt.get("anonymous_method")
    if not isinstance(anonymous_method, Mapping):
        raise Qwen3Round2ReviewError("review receipt anonymous method is invalid")
    public_files = anonymous_method.get("public_files")
    allowed_public_files = {PLAYLIST, SCORECARD, "candidate-a.mp3", "candidate-b.mp3", "candidate-c.mp3"}
    if not isinstance(public_files, list) or set(public_files) != allowed_public_files:
        raise Qwen3Round2ReviewError("reviewer-visible files are invalid or leak identity")
    if receipt.get("formal_sample_bindings") != manifest.get("protected_sample_bindings", {}).get("after"):
        raise Qwen3Round2ReviewError("review receipt formal sample binding is stale")
    if receipt["formal_sample_bindings"] != protected_sample_binding(project):
        raise Qwen3Round2ReviewError("formal sample binding changed during review")
    candidates = manifest.get("candidates")
    if not isinstance(candidates, list):
        raise Qwen3Round2ReviewError("audition candidates are unavailable")
    by_mp3 = {candidate.get("mp3_file"): candidate for candidate in candidates if isinstance(candidate, Mapping)}
    media_by_mp3: dict[object, dict[str, float]] = {}
    for candidate in by_mp3.values():
        rendered = _relative_child(root, candidate.get("file"), "review WAV")
        media = candidate.get("media")
        normalization = candidate.get("normalization")
        inspected = _probe_audio(rendered)
        if (
            not isinstance(media, Mapping)
            or not isinstance(normalization, Mapping)
            or not isinstance(media.get("duration_seconds"), (int, float))
            or abs(float(media["duration_seconds"]) - float(inspected["duration_seconds"])) > 0.01
        ):
            raise Qwen3Round2ReviewError("review WAV duration receipt is invalid")
        loudness, true_peak = _measure_wav_loudness(rendered)
        recorded_loudness = normalization.get("measured_integrated_loudness_lufs")
        recorded_peak = normalization.get("measured_true_peak_dbtp")
        if (
            not isinstance(recorded_loudness, (int, float))
            or not isinstance(recorded_peak, (int, float))
            or abs(float(recorded_loudness) - loudness) > 0.11
            or abs(float(recorded_peak) - true_peak) > 0.11
            or abs(loudness - (-19.0)) > 0.25
            or true_peak > -1.9
        ):
            raise Qwen3Round2ReviewError("review WAV loudness receipt is invalid")
        media_by_mp3[candidate.get("mp3_file")] = {
            "duration_seconds": float(media["duration_seconds"]),
            "loudness_lufs": loudness,
            "true_peak_dbtp": true_peak,
        }
    playbacks = receipt.get("playbacks")
    if not isinstance(playbacks, list) or len(playbacks) != len(BLIND_LABELS):
        raise Qwen3Round2ReviewError("review receipt needs exactly three blind playback entries")
    receipt_files: list[str] = []
    for position, (blind_label, playback) in enumerate(zip(BLIND_LABELS, playbacks, strict=True), start=1):
        if not isinstance(playback, Mapping) or playback.get("order") != position or playback.get("blind_label") != blind_label:
            raise Qwen3Round2ReviewError("blind labels or playback order are invalid")
        mp3_file = playback.get("mp3_file")
        candidate = by_mp3.get(mp3_file)
        if candidate is None or not isinstance(mp3_file, str):
            raise Qwen3Round2ReviewError("review playback does not bind to an audition MP3")
        path = _relative_child(root, mp3_file, "review playback")
        if playback.get("mp3_sha256") != candidate.get("mp3_sha256") or sha256_file(path) != candidate.get("mp3_sha256"):
            raise Qwen3Round2ReviewError("review playback MP3 hash is invalid")
        if playback.get("wav_sha256") != candidate.get("sha256"):
            raise Qwen3Round2ReviewError("review playback WAV hash binding is invalid")
        if playback.get("text_sha256") != manifest.get("source", {}).get("text_sha256"):
            raise Qwen3Round2ReviewError("review playback text hash binding is invalid")
        receipt_files.append(mp3_file)
    if len(set(receipt_files)) != len(BLIND_LABELS):
        raise Qwen3Round2ReviewError("each blind playback must use a different candidate")
    playlist = _load_public_text(root, PLAYLIST)
    scorecard = _load_public_text(root, SCORECARD)
    if _playlist_entries(playlist) != receipt_files:
        raise Qwen3Round2ReviewError("playlist order does not match review receipt")
    for filename, text in ((PLAYLIST, playlist), (SCORECARD, scorecard)):
        _must_not_leak_identity(text, filename)
        if "本试听包使用人工智能合成配音。" not in text:
            raise Qwen3Round2ReviewError(f"{filename} is missing the AI voice disclosure")
        for blind_label in BLIND_LABELS:
            if blind_label not in text:
                raise Qwen3Round2ReviewError(f"{filename} is missing {blind_label}")
    for dimension in ("自然度", "成熟权威感", "亲和力", "节奏", "重点表达", "合成瑕疵"):
        if dimension not in scorecard:
            raise Qwen3Round2ReviewError(f"scorecard is missing {dimension}")
    if "需人工盲听" not in scorecard:
        raise Qwen3Round2ReviewError("scorecard must retain the human-listening boundary")
    if receipt.get("candidate_count") != audition_receipt["candidate_count"]:
        raise Qwen3Round2ReviewError("review candidate count is invalid")
    machine_media_checks = [
        {"blind_label": playback["blind_label"], **media_by_mp3[playback["mp3_file"]]}
        for playback in playbacks
    ]
    return {
        "candidate_count": len(playbacks),
        "blind_labels": list(BLIND_LABELS),
        "machine_media_checks": machine_media_checks,
    }
