from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont
import pytest

import app.services.benchmark_2p5d_sample as sample_module
from app.services.benchmark_2p5d_sample import (
    ASSET_SHA256,
    SAMPLE_DURATION_SECONDS,
    VOICE_SHA256,
    Sample2p5dError,
    _verify_full_existing_package,
    _layer_set,
    _render_frame,
    assert_no_publish_contract,
    build_encoded_frame_qa,
    build_production_text_inventory,
    build_request_sha256,
    build_storyboard,
    build_subtitle_cues,
    default_rewrite_payload,
    inspect_render,
    normalize_narration,
    render_animation,
    validate_green_concept,
    validate_hash_bound_file,
    verify_existing_package,
    write_srt,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOG = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v2.json"
)
VOICE_MANIFEST = (
    PROJECT_ROOT / "09_泛健康日更" / "benchmark" / "authorized-voice-manifest-v1.json"
)
COMMITTED_SAMPLE = (
    PROJECT_ROOT / "09_泛健康日更" / "work" / "benchmark-replica-v1" / "sample-003-2p5d"
)
CLI = PROJECT_ROOT / "09_泛健康日更" / "scripts" / "render_benchmark_2p5d_sample.py"


def test_hash_gate_rejects_any_voice_or_visual_byte_change(tmp_path: Path) -> None:
    """Removing byte binding would render with an unauthorized voice or wrong image."""
    voice = tmp_path / "voice.wav"
    visual = tmp_path / "visual.png"
    voice.write_bytes(b"authorized voice fixture")
    visual.write_bytes(b"authorized visual fixture")
    voice_hash = hashlib.sha256(voice.read_bytes()).hexdigest()
    visual_hash = hashlib.sha256(visual.read_bytes()).hexdigest()

    assert validate_hash_bound_file(voice, voice_hash, "voice") == voice_hash
    assert validate_hash_bound_file(visual, visual_hash, "visual") == visual_hash

    voice.write_bytes(voice.read_bytes() + b"tamper")
    visual.write_bytes(visual.read_bytes() + b"tamper")
    with pytest.raises(Sample2p5dError, match="voice SHA-256"):
        validate_hash_bound_file(voice, voice_hash, "voice")
    with pytest.raises(Sample2p5dError, match="visual SHA-256"):
        validate_hash_bound_file(visual, visual_hash, "visual")

    assert len(VOICE_SHA256) == 64
    assert len(ASSET_SHA256) == 64


def test_actual_rewrite_is_bound_to_task2_green_production_gate() -> None:
    """Bypassing Task 2 could let a copied or medical-risk concept reach rendering."""
    rewrite = default_rewrite_payload()

    receipt = validate_green_concept(CATALOG, rewrite)

    assert receipt["source_topic_id"] == "topic-seed-06"
    assert receipt["source_title"] == "决定减肥前最应该做的是什么？"
    assert receipt["rewritten_title"] == "饭后犯困，先别只怪这一顿：连续观察3个变量"
    assert receipt["classification"] == "green"
    assert receipt["production_allowed"] is True

    unsafe = rewrite | {"rewritten_title": "快速减肥后饭后犯困怎么处理"}
    with pytest.raises(Sample2p5dError, match="green"):
        validate_green_concept(CATALOG, unsafe)


def test_green_gate_covers_every_bound_rendered_text_surface() -> None:
    """A safe concept must not hide yellow/red copy in storyboard, subtitles, or chart labels."""
    rewrite = default_rewrite_payload()
    storyboard = build_storyboard()
    cues = build_subtitle_cues()
    inventory = build_production_text_inventory(rewrite, storyboard, cues)

    assert "日常观察 · 非诊断" in inventory["texts"]
    assert "把久坐和移动一起记下" in inventory["texts"]
    assert inventory["text_count"] == len(inventory["texts"])
    assert len(inventory["sha256"]) == 64

    unsafe_storyboard = json.loads(json.dumps(storyboard, ensure_ascii=False))
    unsafe_storyboard["phases"][0]["supporting_text"] = "七天快速减肥"
    with pytest.raises(Sample2p5dError, match="production text.*green"):
        validate_green_concept(
            CATALOG,
            rewrite,
            storyboard=unsafe_storyboard,
            cues=cues,
        )

    unsafe_cues = [dict(cue) for cue in cues]
    unsafe_cues[0]["text"] = "减肥药剂量建议"
    with pytest.raises(Sample2p5dError, match="production text.*green"):
        validate_green_concept(
            CATALOG,
            rewrite,
            storyboard=storyboard,
            cues=unsafe_cues,
        )


def test_subtitles_shift_by_actual_trim_and_never_overflow_video(
    tmp_path: Path,
) -> None:
    """Forgetting the 4.7 second shift would visibly desynchronize every subtitle."""
    cues = build_subtitle_cues()

    assert cues[0]["start_seconds"] == pytest.approx(0.47)
    assert cues[0]["end_seconds"] == pytest.approx(2.89)
    assert cues[-1]["start_seconds"] == pytest.approx(32.57)
    assert cues[-1]["end_seconds"] == pytest.approx(36.27)
    assert all(
        0 <= cue["start_seconds"] < cue["end_seconds"] <= SAMPLE_DURATION_SECONDS
        for cue in cues
    )
    assert all(len(cue["text"]) <= 18 for cue in cues)

    destination = tmp_path / "subtitles.srt"
    write_srt(destination, cues)
    payload = destination.read_text(encoding="utf-8")
    assert "00:00:00,470 --> 00:00:02,890" in payload
    assert "可能更容易找出到底是什么原因" in payload


def test_storyboard_labels_every_programmatic_chart_as_illustrative() -> None:
    """Dropping the label could make invented chart values look like clinical data."""
    storyboard = build_storyboard()

    assert [phase["id"] for phase in storyboard["phases"]] == [
        "hook",
        "multiple_causes",
        "sleep",
        "activity",
        "three_day_log",
        "conclusion",
    ]
    assert storyboard["phases"][0]["end_seconds"] <= 2.0
    charts = [chart for phase in storyboard["phases"] for chart in phase["charts"]]
    assert charts
    assert all(chart["data_status"] == "示意记录" for chart in charts)
    tracks = next(
        phase for phase in storyboard["phases"] if phase["id"] == "three_day_log"
    )
    assert tracks["track_labels"] == ["睡眠", "吃饭", "活动"]


def test_safety_footer_requires_a_doctor_or_medical_professional() -> None:
    """A generic professional must not satisfy the clinician escalation contract."""
    footer = build_storyboard()["safety_footer"]

    assert "医生" in footer or "医疗专业人员" in footer
    assert "请与专业人员讨论" not in footer


def test_safety_footer_lines_fit_the_burned_panel_at_render_font_size() -> None:
    """Adding clinical wording must not push the footer outside its safe panel."""
    storyboard = build_storyboard()
    lines = storyboard["safety_footer_lines"]
    font = ImageFont.truetype(
        str(PROJECT_ROOT / "resource" / "fonts" / "MicrosoftYaHeiNormal.ttc"),
        size=15,
        index=0,
    )
    draw = ImageDraw.Draw(Image.new("RGB", (540, 960)))

    assert lines == [
        "若白天困倦持续、原因不明或影响生活，",
        "请咨询医生或医疗专业人员。",
    ]
    assert all(draw.textbbox((0, 0), line, font=font)[2] <= 420 for line in lines)


def test_visual_source_uses_one_pixel_layer_at_review_timestamps(
    tmp_path: Path,
) -> None:
    """Duplicating full-image mattes would reintroduce head and table ghosting."""
    asset = tmp_path / "semantic-scene.png"
    image = Image.new("RGB", (540, 960), "#f3e5cf")
    draw = ImageDraw.Draw(image)
    draw.ellipse((195, 325, 345, 475), fill="#202020")
    draw.rectangle((90, 560, 450, 580), fill="#6a482b")
    image.save(asset)

    layers = _layer_set(asset)

    assert len(layers) == 1
    storyboard = build_storyboard()
    cues = build_subtitle_cues()
    for timestamp in (20.0, 34.2, 36.2):
        frame = _render_frame(
            layers,
            time_seconds=timestamp,
            duration_seconds=SAMPLE_DURATION_SECONDS,
            storyboard=storyboard,
            cues=cues,
        )
        assert frame.size == (540, 960)


def test_depth_mesh_is_a_mutually_exclusive_continuous_canvas_partition() -> None:
    """Overlapping source-image layers or mesh gaps would restore ghosts/seams."""
    build_plan = getattr(sample_module, "_depth_mesh_plan", None)
    assert callable(build_plan), "the flattened renderer has no depth mesh"

    cells = build_plan(
        time_seconds=20.0,
        duration_seconds=SAMPLE_DURATION_SECONDS,
    )
    width, height = 540, 960
    coverage = bytearray(width * height)
    shared_source_nodes: dict[tuple[int, int], tuple[float, float]] = {}
    for destination, source_quad in cells:
        left, top, right, bottom = destination
        assert 0 <= left < right <= width
        assert 0 <= top < bottom <= height
        for y in range(top, bottom):
            row = y * width
            for x in range(left, right):
                coverage[row + x] += 1
        source_corners = (
            source_quad[0:2],
            source_quad[2:4],
            source_quad[4:6],
            source_quad[6:8],
        )
        destination_corners = (
            (left, top),
            (left, bottom),
            (right, bottom),
            (right, top),
        )
        for node, source in zip(destination_corners, source_corners, strict=True):
            if node in shared_source_nodes:
                assert source == pytest.approx(shared_source_nodes[node], abs=1e-9)
            else:
                shared_source_nodes[node] = source

    assert set(coverage) == {1}


def test_image_depths_and_programmatic_panel_have_distinct_nonzero_motion() -> None:
    """A single global Ken Burns transform is not layered 2.5D parallax."""
    build_tracks = getattr(sample_module, "_parallax_motion_tracks", None)
    assert callable(build_tracks), "the flattened renderer has no depth tracks"

    tracks = build_tracks(
        time_seconds=20.0,
        duration_seconds=SAMPLE_DURATION_SECONDS,
    )
    image_tracks = [
        tracks["background"],
        tracks["subject_table"],
        tracks["foreground_props"],
    ]
    image_vectors = {
        (
            round(track["dx"], 3),
            round(track["dy"], 3),
            round(track["scale"], 5),
        )
        for track in image_tracks
    }

    assert len(image_vectors) == 3
    assert all(
        abs(track["dx"]) >= 0.25
        and abs(track["dy"]) >= 0.05
        and abs(track["scale"] - 1.0) >= 0.005
        for track in image_tracks
    )
    assert abs(image_tracks[-1]["dx"] - image_tracks[0]["dx"]) >= 2.0
    panel = tracks["programmatic_panel"]
    assert panel["z_speed"] not in {track["z_speed"] for track in image_tracks}


def test_no_publish_contract_rejects_interface_or_enabled_flag() -> None:
    """A review-only sample must never quietly acquire upload or publish behavior."""
    safe = {
        "status": "draft_ready_for_human_review",
        "artifacts": [{"path": "render/draft.mp4"}],
    }
    assert_no_publish_contract(safe)

    with pytest.raises(Sample2p5dError, match="publish"):
        assert_no_publish_contract(safe | {"publish_interface": "/publish"})
    with pytest.raises(Sample2p5dError, match="publish"):
        assert_no_publish_contract(safe | {"automatic_publishing": False})
    with pytest.raises(Sample2p5dError, match="upload"):
        assert_no_publish_contract(safe | {"cloud_upload": False})


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
def test_render_inspection_enforces_duration_format_and_audio(tmp_path: Path) -> None:
    """A hash alone cannot catch the wrong canvas, frame rate, duration, or silent MP4."""
    draft = tmp_path / "draft.mp4"
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#243833:s=1080x1920:r=24:d=1",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=mono:d=1",
        "-shortest",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(draft),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr

    inspection = inspect_render(draft, expected_duration=1.0)

    assert inspection["width"] == 1080
    assert inspection["height"] == 1920
    assert inspection["fps"] == 24.0
    assert inspection["duration_seconds"] == pytest.approx(1.0, abs=0.05)
    assert inspection["has_audio"] is True
    with pytest.raises(Sample2p5dError, match="duration"):
        inspect_render(draft, expected_duration=2.0)


def test_existing_package_is_idempotent_and_tamper_evident(tmp_path: Path) -> None:
    """A repeated request must not overwrite valid output or accept modified artifacts."""
    root = tmp_path / "sample"
    root.mkdir()
    artifact = root / "storyboard-v1.json"
    artifact.write_text("{}", encoding="utf-8")
    request_sha256 = build_request_sha256(
        voice_sha256="a" * 64,
        voice_manifest_sha256="d" * 64,
        asset_sha256="b" * 64,
        catalog_sha256="c" * 64,
        production_text_sha256="e" * 64,
        rewrite=default_rewrite_payload(),
    )
    manifest = {
        "schema": "benchmark-2p5d-review-pack-manifest-v1",
        "status": "render_complete",
        "request_sha256": request_sha256,
        "artifacts": [
            {
                "path": "storyboard-v1.json",
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "bytes": artifact.stat().st_size,
            }
        ],
    }
    (root / "review-pack-manifest-v1.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    before = artifact.stat().st_mtime_ns
    receipt = verify_existing_package(root, request_sha256)
    assert receipt["status"] == "render_complete"
    assert artifact.stat().st_mtime_ns == before

    artifact.write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(Sample2p5dError, match="artifact"):
        verify_existing_package(root, request_sha256)


def test_request_fingerprint_binds_visual_and_safety_contract() -> None:
    """A renderer/footer change must invalidate an older otherwise-valid package."""
    common = {
        "voice_sha256": "a" * 64,
        "voice_manifest_sha256": "d" * 64,
        "asset_sha256": "b" * 64,
        "catalog_sha256": "c" * 64,
        "production_text_sha256": "e" * 64,
        "rewrite": default_rewrite_payload(),
    }

    original = build_request_sha256(
        **common,
        render_contract={
            "source_pixel_layer_count": 3,
            "safety_footer": "generic professional",
        },
    )
    remediated = build_request_sha256(
        **common,
        render_contract={
            "source_pixel_layer_count": 1,
            "safety_footer": "doctor or medical professional",
        },
    )

    assert original != remediated


def test_request_fingerprint_binds_voice_manifest_authorization() -> None:
    common = {
        "voice_sha256": "a" * 64,
        "asset_sha256": "b" * 64,
        "catalog_sha256": "c" * 64,
        "production_text_sha256": "e" * 64,
        "rewrite": default_rewrite_payload(),
    }

    first = build_request_sha256(
        **common,
        voice_manifest_sha256="d" * 64,
    )
    second = build_request_sha256(
        **common,
        voice_manifest_sha256="f" * 64,
    )

    assert first != second


def test_committed_review_package_matches_current_catalog_and_authorization() -> None:
    """The checked-in sample must not remain bound to a superseded catalog or voice claim."""
    rewrite = default_rewrite_payload()
    storyboard = build_storyboard()
    cues = build_subtitle_cues()
    production_text = build_production_text_inventory(rewrite, storyboard, cues)
    request_sha256 = build_request_sha256(
        voice_sha256=VOICE_SHA256,
        voice_manifest_sha256=hashlib.sha256(VOICE_MANIFEST.read_bytes()).hexdigest(),
        asset_sha256=ASSET_SHA256,
        catalog_sha256=hashlib.sha256(CATALOG.read_bytes()).hexdigest(),
        production_text_sha256=production_text["sha256"],
        rewrite=rewrite,
    )

    manifest = _verify_full_existing_package(COMMITTED_SAMPLE, request_sha256)

    assert manifest["request_sha256"] == request_sha256


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
def test_narration_normalization_preserves_trim_duration_and_audio_shape(
    tmp_path: Path,
) -> None:
    """Using a speed filter or one-pass volume guess would violate the voice contract."""
    source = tmp_path / "source.wav"
    normalized = tmp_path / "normalized.wav"
    generated = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=2",
            "-ac",
            "2",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert generated.returncode == 0, generated.stderr

    receipt = normalize_narration(
        source,
        normalized,
        trim_start=0.5,
        trim_end=1.5,
    )

    assert receipt["duration_seconds"] == pytest.approx(1.0, abs=0.02)
    assert receipt["sample_rate"] == 48000
    assert receipt["channels"] == 1
    assert receipt["integrated_loudness_lufs"] == pytest.approx(-19.0, abs=0.3)
    assert receipt["true_peak_dbtp"] <= -1.8
    assert receipt["pitch_or_speed_change"] is False


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
def test_animation_renderer_creates_dynamic_vertical_h264_with_burned_text(
    tmp_path: Path,
) -> None:
    """A static or silent placeholder must not satisfy the animation render path."""
    from PIL import Image, ImageDraw

    asset = tmp_path / "asset.png"
    image = Image.new("RGB", (540, 960), "#f3e5cf")
    draw = ImageDraw.Draw(image)
    draw.ellipse((120, 300, 420, 800), fill="#78917c")
    image.save(asset)
    audio = tmp_path / "audio.wav"
    generated = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=1",
            str(audio),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert generated.returncode == 0, generated.stderr
    draft = tmp_path / "draft.mp4"

    render_animation(
        asset,
        audio,
        draft,
        duration_seconds=1.0,
        fps=24,
    )

    inspection = inspect_render(draft, expected_duration=1.0)
    assert inspection["video_codec"] == "h264"
    assert inspection["pixel_format"] == "yuv420p"
    frame_hashes = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(draft),
            "-map",
            "0:v:0",
            "-f",
            "framemd5",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert frame_hashes.returncode == 0, frame_hashes.stderr
    hashes = {
        line.rsplit(",", maxsplit=1)[-1].strip()
        for line in frame_hashes.stdout.splitlines()
        if line and not line.startswith("#")
    }
    assert len(hashes) > 1

    encoded_qa = tmp_path / "encoded-critical-frame-qa.png"
    receipt = build_encoded_frame_qa(
        draft,
        encoded_qa,
        timestamps=(0.2, 0.5, 0.8),
    )
    with Image.open(encoded_qa) as sheet:
        assert sheet.size == (1080, 640)
    assert receipt["source"] == "decoded_final_mp4"
    assert receipt["timestamps_seconds"] == [0.2, 0.5, 0.8]
    assert receipt["sha256"] == hashlib.sha256(encoded_qa.read_bytes()).hexdigest()


def test_cli_hash_mismatch_fails_closed_before_creating_output(tmp_path: Path) -> None:
    """Preflight order must prevent staging or rendering from unbound source bytes."""
    voice = tmp_path / "wrong.wav"
    visual = tmp_path / "wrong.png"
    voice.write_bytes(b"wrong voice")
    visual.write_bytes(b"wrong visual")
    output = tmp_path / "sample"

    completed = subprocess.run(
        [
            sys.executable,
            str(CLI),
            "--catalog",
            str(CATALOG),
            "--voice",
            str(voice),
            "--voice-manifest",
            str(VOICE_MANIFEST),
            "--asset",
            str(visual),
            "--output",
            str(output),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert completed.returncode == 3
    assert "authorization" in json.loads(completed.stdout)["error"]
    assert not output.exists()
    assert not list(tmp_path.glob(".sample.staging-*"))
