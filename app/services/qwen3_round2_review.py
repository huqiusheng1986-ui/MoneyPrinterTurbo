"""Validate the separated, identity-free Qwen3 round-two review delivery."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping

from app.services.qwen3_round2_audition import _probe_audio, _relative_child, protected_sample_binding, sha256_file, validate_audition_pack


REVIEW_SCHEMA = "qwen3-tts-round2-blind-review-v1"
REVIEW_RECEIPT = "blind-review-receipt-v1.json"
DELIVERY_DIRECTORY = "blind-delivery"
DELIVERY_PLAYLIST = "blind-playback-order-v1.m3u"
DELIVERY_SCORECARD = "blind-scorecard-v1.md"
DELIVERY_DISCLOSURE = "AI-披露.txt"
DELIVERY_HASHES = "hashes-v1.json"
BLIND_LABELS = ["试听-01", "试听-02", "试听-03"]
BLIND_MP3_FILES = [f"{label}.mp3" for label in BLIND_LABELS]
DELIVERY_FILES = frozenset({DELIVERY_PLAYLIST, DELIVERY_SCORECARD, DELIVERY_DISCLOSURE, DELIVERY_HASHES, *BLIND_MP3_FILES})
IDENTITY_TERMS = ("candidate-", "qwen", "customvoice", "voicedesign", "uncle_fu", "speaker", "engine", "model", "seed", "revision", "manifest", "receipt", "raw/")
LOUDNORM_JSON_RE = re.compile(r"\{\s*\"input_i\"\s*:.*?\}", re.DOTALL)
MP3_LOUDNESS_SPREAD_MAX_LU = 0.25
MP3_TRUE_PEAK_SPREAD_MAX_DB = 0.25


class Qwen3Round2ReviewError(ValueError):
    """The reviewer delivery is incomplete, unbound, or leaks identity."""


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Qwen3Round2ReviewError(f"cannot read review JSON: {path}") from exc
    if not isinstance(value, dict):
        raise Qwen3Round2ReviewError("review JSON must be an object")
    return value


def _load_text(root: Path, filename: str) -> str:
    try:
        return (root / filename).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise Qwen3Round2ReviewError(f"cannot read blind-delivery file: {filename}") from exc


def _delivery_root(root: Path) -> Path:
    delivery = root / DELIVERY_DIRECTORY
    try:
        resolved = delivery.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise Qwen3Round2ReviewError("blind-delivery directory is invalid") from exc
    children = list(resolved.iterdir()) if resolved.is_dir() and not resolved.is_symlink() else []
    if any(not child.is_file() or child.is_symlink() for child in children) or {child.name for child in children} != DELIVERY_FILES:
        raise Qwen3Round2ReviewError("blind-delivery file allowlist is invalid")
    return resolved


def _playlist_entries(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _must_not_leak_identity(text: str, filename: str) -> None:
    if any(term in text.casefold() for term in IDENTITY_TERMS):
        raise Qwen3Round2ReviewError(f"{filename} leaks an engine, model, or source identity")


def _measure_audio_loudness(path: Path) -> tuple[float, float]:
    completed = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "loudnorm=I=-19:TP=-2:LRA=11:print_format=json", "-f", "null", "-"], check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement failed")
    match = LOUDNORM_JSON_RE.search(completed.stdout + completed.stderr)
    if match is None:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was incomplete")
    try:
        payload = json.loads(match.group(0))
        loudness, true_peak = float(payload["input_i"]), float(payload["input_tp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was invalid") from exc
    if not math.isfinite(loudness) or not math.isfinite(true_peak):
        raise Qwen3Round2ReviewError("ffmpeg loudness measurement was non-finite")
    return loudness, true_peak


def _validate_wav_measurement(root: Path, candidate: Mapping[str, object]) -> dict[str, float]:
    rendered = _relative_child(root, candidate.get("file"), "review WAV")
    media, normalization, inspected = candidate.get("media"), candidate.get("normalization"), _probe_audio(rendered)
    if not isinstance(media, Mapping) or not isinstance(normalization, Mapping) or not isinstance(media.get("duration_seconds"), (int, float)) or abs(float(media["duration_seconds"]) - float(inspected["duration_seconds"])) > 0.01:
        raise Qwen3Round2ReviewError("review WAV duration receipt is invalid")
    loudness, true_peak = _measure_audio_loudness(rendered)
    recorded_loudness = normalization.get("measured_integrated_loudness_lufs")
    recorded_peak = normalization.get("measured_true_peak_dbtp")
    if not isinstance(recorded_loudness, (int, float)) or not isinstance(recorded_peak, (int, float)) or abs(float(recorded_loudness) - loudness) > 0.11 or abs(float(recorded_peak) - true_peak) > 0.11 or abs(loudness + 19.0) > 0.25 or true_peak > -1.9:
        raise Qwen3Round2ReviewError("review WAV loudness receipt is invalid")
    return {"duration_seconds": float(media["duration_seconds"]), "loudness_lufs": loudness, "true_peak_dbtp": true_peak}


def validate_blind_review_packet(package_root: str | Path, *, project_root: str | Path | None = None) -> dict[str, object]:
    """Validate internal provenance and the physically separated reviewer bundle."""
    root = Path(package_root).resolve(strict=True)
    project = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[2]
    audition_receipt = validate_audition_pack(root, project_root=project)
    manifest, receipt = _load_json(root / "manifest-v1.json"), _load_json(root / REVIEW_RECEIPT)
    if receipt.get("schema") != REVIEW_SCHEMA or receipt.get("status") != "ready_for_manual_blind_listening":
        raise Qwen3Round2ReviewError("review receipt schema or status is invalid")
    disclosure = manifest.get("disclosure")
    if receipt.get("disclosure") != disclosure or not isinstance(disclosure, Mapping):
        raise Qwen3Round2ReviewError("review receipt AI disclosure is invalid")
    method = receipt.get("anonymous_method")
    if not isinstance(method, Mapping) or method.get("delivery_directory") != DELIVERY_DIRECTORY or set(method.get("delivery_files", [])) != DELIVERY_FILES:
        raise Qwen3Round2ReviewError("review receipt blind-delivery boundary is invalid")
    if receipt.get("formal_sample_bindings") != manifest.get("protected_sample_bindings", {}).get("after") or receipt.get("formal_sample_bindings") != protected_sample_binding(project):
        raise Qwen3Round2ReviewError("formal sample binding changed or review receipt is stale")
    candidates = manifest.get("candidates")
    if not isinstance(candidates, list):
        raise Qwen3Round2ReviewError("audition candidates are unavailable")
    by_mp3 = {candidate.get("mp3_file"): candidate for candidate in candidates if isinstance(candidate, Mapping)}
    wav_by_mp3 = {mp3: _validate_wav_measurement(root, candidate) for mp3, candidate in by_mp3.items()}
    playbacks = receipt.get("playbacks")
    if not isinstance(playbacks, list) or len(playbacks) != len(BLIND_LABELS):
        raise Qwen3Round2ReviewError("review receipt needs exactly three blind playback entries")
    delivery, hashes = _delivery_root(root), _load_json(_delivery_root(root) / DELIVERY_HASHES)
    if hashes.get("schema") != "blind-delivery-hashes-v1" or hashes.get("disclosure") != disclosure:
        raise Qwen3Round2ReviewError("blind-delivery hash receipt is invalid")
    hash_playbacks = hashes.get("playbacks")
    if not isinstance(hash_playbacks, list) or len(hash_playbacks) != len(BLIND_LABELS):
        raise Qwen3Round2ReviewError("blind-delivery hash entries are invalid")
    delivery_checks: list[dict[str, float | str]] = []
    source_files: list[str] = []
    for position, (blind_label, playback, hash_entry) in enumerate(zip(BLIND_LABELS, playbacks, hash_playbacks, strict=True), start=1):
        if not isinstance(playback, Mapping) or not isinstance(hash_entry, Mapping):
            raise Qwen3Round2ReviewError("blind playback entry is invalid")
        source_mp3, blind_mp3 = playback.get("source_mp3_file"), playback.get("blind_mp3_file")
        candidate = by_mp3.get(source_mp3)
        if playback.get("order") != position or playback.get("blind_label") != blind_label or blind_mp3 != BLIND_MP3_FILES[position - 1] or candidate is None or not isinstance(source_mp3, str) or not isinstance(blind_mp3, str):
            raise Qwen3Round2ReviewError("blind labels or internal playback mapping are invalid")
        source_path, delivery_path = _relative_child(root, source_mp3, "internal source MP3"), _relative_child(delivery, blind_mp3, "blind-delivery MP3")
        expected_hash = candidate.get("mp3_sha256")
        if playback.get("mp3_sha256") != expected_hash or hash_entry.get("blind_label") != blind_label or hash_entry.get("file") != blind_mp3 or hash_entry.get("mp3_sha256") != expected_hash or sha256_file(source_path) != expected_hash or sha256_file(delivery_path) != expected_hash:
            raise Qwen3Round2ReviewError("blind-delivery MP3 bytes do not bind to the source candidate")
        if playback.get("wav_sha256") != candidate.get("sha256") or playback.get("text_sha256") != manifest.get("source", {}).get("text_sha256"):
            raise Qwen3Round2ReviewError("internal playback provenance binding is invalid")
        inspected = _probe_audio(delivery_path)
        if inspected["sample_rate"] != 48000 or inspected["channels"] != 1 or inspected["codec"] != "mp3" or int(inspected["bit_rate"]) < 160000:
            raise Qwen3Round2ReviewError("blind-delivery MP3 media is invalid")
        loudness, true_peak = _measure_audio_loudness(delivery_path)
        delivery_checks.append({"blind_label": blind_label, "duration_seconds": float(inspected["duration_seconds"]), "loudness_lufs": loudness, "true_peak_dbtp": true_peak})
        source_files.append(source_mp3)
    if len(set(source_files)) != len(BLIND_LABELS):
        raise Qwen3Round2ReviewError("blind playback entries must be one-to-one")
    if max(item["loudness_lufs"] for item in delivery_checks) - min(item["loudness_lufs"] for item in delivery_checks) > MP3_LOUDNESS_SPREAD_MAX_LU:
        raise Qwen3Round2ReviewError("blind-delivery MP3 loudness spread exceeds the acceptance threshold")
    if max(item["true_peak_dbtp"] for item in delivery_checks) - min(item["true_peak_dbtp"] for item in delivery_checks) > MP3_TRUE_PEAK_SPREAD_MAX_DB:
        raise Qwen3Round2ReviewError("blind-delivery MP3 true-peak spread exceeds the acceptance threshold")
    playlist, scorecard, disclosure_text, hash_text = _load_text(delivery, DELIVERY_PLAYLIST), _load_text(delivery, DELIVERY_SCORECARD), _load_text(delivery, DELIVERY_DISCLOSURE), _load_text(delivery, DELIVERY_HASHES)
    if _playlist_entries(playlist) != BLIND_MP3_FILES:
        raise Qwen3Round2ReviewError("blind-delivery playlist order is invalid")
    for filename, text in ((DELIVERY_PLAYLIST, playlist), (DELIVERY_SCORECARD, scorecard), (DELIVERY_DISCLOSURE, disclosure_text), (DELIVERY_HASHES, hash_text)):
        _must_not_leak_identity(text, filename)
        if "本试听包使用人工智能合成配音。" not in text:
            raise Qwen3Round2ReviewError(f"{filename} is missing the AI voice disclosure")
    for blind_label in BLIND_LABELS:
        if blind_label not in playlist or blind_label not in scorecard:
            raise Qwen3Round2ReviewError(f"blind-delivery material is missing {blind_label}")
    for dimension in ("自然度", "成熟权威感", "亲和力", "节奏", "重点表达", "合成瑕疵"):
        if dimension not in scorecard:
            raise Qwen3Round2ReviewError(f"scorecard is missing {dimension}")
    if "需人工盲听" not in scorecard or receipt.get("candidate_count") != audition_receipt["candidate_count"]:
        raise Qwen3Round2ReviewError("scorecard or candidate-count receipt is invalid")
    wav_checks = [{"blind_label": playback["blind_label"], **wav_by_mp3[playback["source_mp3_file"]]} for playback in playbacks]
    return {"candidate_count": len(playbacks), "blind_labels": list(BLIND_LABELS), "wav_media_checks": wav_checks, "delivery_mp3_media_checks": delivery_checks, "mp3_loudness_spread_max_lu": MP3_LOUDNESS_SPREAD_MAX_LU, "mp3_true_peak_spread_max_db": MP3_TRUE_PEAK_SPREAD_MAX_DB}
