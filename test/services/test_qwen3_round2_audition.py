from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType

import pytest

from app.services.qwen3_round2_audition import (
    Qwen3Round2AuditionError,
    SCHEMA,
    protected_sample_binding,
    sha256_file,
    validate_audition_pack,
)


AUDITION_TEXT = (
    "你是不是也有过这种时候？中午饭刚吃完，眼皮就开始打架。很多人第一反应就是："
    "是不是这顿饭吃错了？先别急，真不一定。昨晚没睡踏实，上午又一直坐着，人到了中午，"
    "本来就容易没精神。"
)


@pytest.fixture(autouse=True)
def _isolate_pack_contract_tests(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Unit packs authenticate their modeled provenance in dedicated receipt tests."""
    if request.node.name.startswith("test_model_runtime_receipts_"):
        return
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.validate_model_runtime_receipts",
        lambda *args, **kwargs: None,
    )


def _run(*command: str) -> None:
    subprocess.run(command, check=True, capture_output=True, text=True)


def _render_module() -> ModuleType:
    script = (
        Path(__file__).resolve().parents[2]
        / "09_泛健康日更"
        / "scripts"
        / "render_qwen3_round2_auditions.py"
    )
    spec = importlib.util.spec_from_file_location("render_qwen3_round2_auditions", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_renderer_has_no_manifest_refresh_entrypoint() -> None:
    """A validator must not ship an option that can reset recorded baselines."""
    script = (
        Path(__file__).resolve().parents[2]
        / "09_泛健康日更"
        / "scripts"
        / "render_qwen3_round2_auditions.py"
    )
    completed = subprocess.run(
        [sys.executable, str(script), "--refresh-provenance"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 2
    assert "unrecognized arguments: --refresh-provenance" in completed.stderr


def _write_model_download_receipt(
    model_path: Path, *, revision: str, model_bytes: bytes = b"official model"
) -> None:
    tokenizer_bytes = b"official speech tokenizer"
    (model_path / "speech_tokenizer").mkdir(parents=True)
    (model_path / "model.safetensors").write_bytes(model_bytes)
    (model_path / "speech_tokenizer" / "model.safetensors").write_bytes(tokenizer_bytes)
    metadata = model_path / ".cache" / "huggingface" / "download"
    (metadata / "speech_tokenizer").mkdir(parents=True)
    (metadata / "model.safetensors.metadata").write_text(
        f"{revision}\n{hashlib.sha256(b'official model').hexdigest()}\n1.0\n",
        encoding="utf-8",
    )
    (metadata / "speech_tokenizer" / "model.safetensors.metadata").write_text(
        f"{revision}\n{hashlib.sha256(tokenizer_bytes).hexdigest()}\n1.0\n",
        encoding="utf-8",
    )


def test_runtime_receipt_requires_every_runtime_file_and_model_card_license(
    tmp_path: Path,
) -> None:
    """A revision alone is insufficient to authenticate an executable model directory."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    model_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    revision = "a" * 40
    model_dir = _write_complete_model_runtime(tmp_path, module, model_id, revision)

    receipt = module.build_model_runtime_receipt(
        tmp_path, model_id=model_id, revision=revision
    )

    assert receipt["model_card_license"] == "apache-2.0"
    assert len(receipt["runtime_files"]) == len(module.MODEL_RUNTIME_FILES)
    (model_dir / "config.json").unlink()
    with pytest.raises(Qwen3Round2AuditionError, match="runtime file"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)


def _write_complete_model_runtime(
    model_root: Path, module: ModuleType, model_id: str, revision: str
) -> Path:
    model_dir = model_root / model_id.removeprefix("Qwen/")
    metadata_root = model_dir / ".cache" / "huggingface" / "download"
    for relative_name in module.MODEL_RUNTIME_FILES:
        path = model_dir / relative_name
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            b"---\nlicense: apache-2.0\n---\n# Model\n"
            if relative_name == "README.md"
            else relative_name.encode("utf-8")
        )
        path.write_bytes(payload)
        metadata = metadata_root / f"{relative_name}.metadata"
        metadata.parent.mkdir(parents=True, exist_ok=True)
        metadata.write_text(
            f"{revision}\n{hashlib.sha256(payload).hexdigest()}\n0\n", encoding="utf-8"
        )
    return model_dir


def test_runtime_receipt_rejects_metadata_revision_and_license_tampering(
    tmp_path: Path,
) -> None:
    """All runtime files must agree on revision and the model card's YAML license."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    model_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    revision = "a" * 40
    model_dir = _write_complete_model_runtime(tmp_path, module, model_id, revision)
    metadata = model_dir / ".cache" / "huggingface" / "download" / "config.json.metadata"
    metadata.write_text(f"{'b' * 40}\netag\n0\n", encoding="utf-8")

    with pytest.raises(Qwen3Round2AuditionError, match="metadata revision"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)

    _write_complete_model_runtime(tmp_path, module, model_id, revision)
    (model_dir / "README.md").write_text("---\nlicense: mit\n---\n", encoding="utf-8")
    readme_metadata = model_dir / ".cache" / "huggingface" / "download" / "README.md.metadata"
    readme_metadata.write_text(
        f"{revision}\n{sha256_file(model_dir / 'README.md')}\n0\n", encoding="utf-8"
    )
    with pytest.raises(Qwen3Round2AuditionError, match="license"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)


def test_runtime_receipt_requires_a_supported_metadata_etag(tmp_path: Path) -> None:
    """Every locally cached runtime file must retain its upstream content ETag."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    model_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    revision = "a" * 40
    model_dir = _write_complete_model_runtime(tmp_path, module, model_id, revision)
    metadata = model_dir / ".cache" / "huggingface" / "download" / "config.json.metadata"
    metadata.write_text(f"{revision}\n\n0\n", encoding="utf-8")

    with pytest.raises(Qwen3Round2AuditionError, match="ETag is missing"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)


def test_runtime_receipt_rejects_sha256_metadata_etag_mismatch(tmp_path: Path) -> None:
    """A SHA-256 cache ETag must equal the full runtime file's bytes."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    model_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    revision = "a" * 40
    model_dir = _write_complete_model_runtime(tmp_path, module, model_id, revision)
    metadata = model_dir / ".cache" / "huggingface" / "download" / "model.safetensors.metadata"
    metadata.write_text(f"{revision}\n{'f' * 64}\n0\n", encoding="utf-8")

    with pytest.raises(Qwen3Round2AuditionError, match="SHA-256 ETag"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)


def test_runtime_receipt_rejects_git_blob_metadata_etag_mismatch(tmp_path: Path) -> None:
    """A 40-character cache ETag is a Git blob SHA-1, not just a revision label."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    model_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    revision = "a" * 40
    model_dir = _write_complete_model_runtime(tmp_path, module, model_id, revision)
    metadata = model_dir / ".cache" / "huggingface" / "download" / "config.json.metadata"
    metadata.write_text(f"{revision}\n{'f' * 40}\n0\n", encoding="utf-8")

    with pytest.raises(Qwen3Round2AuditionError, match="Git blob SHA-1 ETag"):
        module.build_model_runtime_receipt(tmp_path, model_id=model_id, revision=revision)


def test_model_runtime_receipts_reject_synchronized_revision_or_file_tampering(
    tmp_path: Path,
) -> None:
    """The manifest receipt must bind every runtime byte to the fixed revisions."""
    module = importlib.import_module("app.services.qwen3_round2_audition")
    custom_revision = "a" * 40
    design_revision = "b" * 40
    custom_id = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    design_id = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    custom_dir = _write_complete_model_runtime(
        tmp_path, module, custom_id, custom_revision
    )
    _write_complete_model_runtime(tmp_path, module, design_id, design_revision)
    model_source = {
        "custom_voice_revision": custom_revision,
        "voice_design_revision": design_revision,
        "runtime_receipts": {
            "custom_voice": module.build_model_runtime_receipt(
                tmp_path, model_id=custom_id, revision=custom_revision
            ),
            "voice_design": module.build_model_runtime_receipt(
                tmp_path, model_id=design_id, revision=design_revision
            ),
        },
    }

    module.validate_model_runtime_receipts(model_source, model_root=tmp_path)
    (custom_dir / "config.json").write_bytes(b"modified runtime config")
    with pytest.raises(Qwen3Round2AuditionError, match="SHA-256 ETag"):
        module.validate_model_runtime_receipts(model_source, model_root=tmp_path)
    config_metadata = custom_dir / ".cache" / "huggingface" / "download" / "config.json.metadata"
    config_metadata.write_text(
        f"{custom_revision}\n{sha256_file(custom_dir / 'config.json')}\n0\n",
        encoding="utf-8",
    )
    with pytest.raises(Qwen3Round2AuditionError, match="receipt does not match"):
        module.validate_model_runtime_receipts(model_source, model_root=tmp_path)

    _write_complete_model_runtime(tmp_path, module, custom_id, custom_revision)
    synchronized = json.loads(json.dumps(model_source))
    synchronized["custom_voice_revision"] = "c" * 40
    synchronized["runtime_receipts"]["custom_voice"]["revision"] = "c" * 40
    for item in synchronized["runtime_receipts"]["custom_voice"]["runtime_files"]:
        item["metadata_revision"] = "c" * 40
    with pytest.raises(Qwen3Round2AuditionError, match="metadata revision"):
        module.validate_model_runtime_receipts(synchronized, model_root=tmp_path)


def _make_pack(tmp_path: Path, project_root: Path) -> Path:
    package = tmp_path / "qwen3-round2"
    raw_dir = package / "raw"
    package.mkdir()
    raw_dir.mkdir()
    seed = tmp_path / "seed.wav"
    normalized = tmp_path / "normalized.wav"
    mp3 = tmp_path / "normalized.mp3"
    _run(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=220:duration=0.25:sample_rate=48000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s24le",
        str(seed),
    )
    shutil.copyfile(seed, normalized)
    _run("ffmpeg", "-y", "-i", str(normalized), "-ar", "48000", "-ac", "1", "-b:a", "192k", str(mp3))

    bindings = {
        "official_review_pack_manifest_sha256": "1" * 64,
        "official_review_pack_sha256": "2" * 64,
        "official_draft_sha256": "3" * 64,
        "official_voice_provenance_sha256": "4" * 64,
        "take05_full_sha256": "5" * 64,
        "authorized_voice_manifest_sha256": "6" * 64,
    }
    candidates = []
    text_sha256 = hashlib.sha256(AUDITION_TEXT.encode("utf-8")).hexdigest()
    for suffix in "abc":
        candidate_id = f"candidate-{suffix}"
        wav_path = package / f"{candidate_id}.wav"
        mp3_path = package / f"{candidate_id}.mp3"
        raw_path = raw_dir / f"{candidate_id}.wav"
        shutil.copyfile(normalized, wav_path)
        shutil.copyfile(mp3, mp3_path)
        shutil.copyfile(seed, raw_path)
        candidates.append(
            {
                "id": candidate_id,
                "file": wav_path.name,
                "mp3_file": mp3_path.name,
                "raw_file": f"raw/{raw_path.name}",
                "sha256": sha256_file(wav_path),
                "mp3_sha256": sha256_file(mp3_path),
                "raw_sha256": sha256_file(raw_path),
                "text_sha256": text_sha256,
                "engine": "Qwen3TTSModel",
                "model": (
                    "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
                    if suffix == "c"
                    else "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
                ),
                "model_license": "Apache-2.0",
                "model_revision": "a" * 40 if suffix == "c" else "0" * 40,
                "generation_method": "generate_voice_design" if suffix == "c" else "generate_custom_voice",
                "voice_design_is_original": suffix == "c",
                "voice_design_fallback": False,
                "media": {"sample_rate": 48000, "channels": 1, "codec": "pcm_s24le"},
                "mp3_media": {
                    "sample_rate": 48000,
                    "channels": 1,
                    "codec": "mp3",
                    "bit_rate": 192000,
                },
            }
        )
    manifest = {
        "schema": SCHEMA,
        "status": "ready_for_blind_listening",
        "source": {"text": AUDITION_TEXT, "text_sha256": text_sha256},
        "policy": {
            "formal_sample_replaced": False,
            "network_audio_upload": False,
            "paid_cloud_calls": False,
            "reference_audio_used": False,
            "target_account_voice_copied_or_cloned": False,
        },
        "disclosure": {"ai_generated_voice": True},
        "protected_sample_bindings": {"before": bindings, "after": bindings},
        "voice_design_attempt": {
            "status": "succeeded",
            "model": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            "method": "generate_voice_design",
        },
        "model_source": {
            "license": "Apache-2.0",
            "official_repository": "https://github.com/QwenLM/Qwen3-TTS",
            "official_models": "https://huggingface.co/Qwen",
            "custom_voice_revision": "0" * 40,
            "voice_design_revision": "a" * 40,
        },
        "candidates": candidates,
    }
    (package / "manifest-v1.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return package


def _rewrite_manifest(package: Path, mutate) -> None:
    path = package / "manifest-v1.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    mutate(manifest)
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _make_protected_project(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    sample = project / "09_泛健康日更" / "work" / "benchmark-replica-v1" / "sample-003-2p5d"
    benchmark = project / "09_泛健康日更" / "benchmark"
    sample.mkdir(parents=True)
    benchmark.mkdir(parents=True)
    artifact = sample / "artifact.txt"
    artifact.write_bytes(b"immutable artifact")
    (sample / "review-pack-manifest-v1.json").write_text(
        json.dumps(
            {
                "schema": "benchmark-2p5d-review-pack-manifest-v1",
                "artifacts": [{"path": "artifact.txt", "sha256": sha256_file(artifact)}],
            }
        ),
        encoding="utf-8",
    )
    (sample / "review-pack-v1.json").write_text("{}", encoding="utf-8")
    render = sample / "render"
    render.mkdir()
    (render / "draft.mp4").write_bytes(b"draft")
    voice_root = tmp_path / "authorized-voice-root"
    voice_root.mkdir()
    direct = voice_root / "take05-full.wav"
    direct.write_bytes(b"authorized take")
    expected_hash = sha256_file(direct)
    (benchmark / "authorized-voice-manifest-v1.json").write_text(
        json.dumps({"selection": {"direct_narration": {"relative_path": "take05-full.wav", "expected_sha256": expected_hash}}}),
        encoding="utf-8",
    )
    (sample / "voice-provenance-v1.json").write_text(
        json.dumps(
            {
                "selected_take": "take05-full",
                "source_filename": "take05-full.wav",
                "source_sha256": expected_hash,
            }
        ),
        encoding="utf-8",
    )
    return project, voice_root


def test_protected_binding_accepts_the_authorized_actual_direct_take(
    tmp_path: Path,
) -> None:
    """The approved manifest must bind to the readable authorized source WAV."""
    project, voice_root = _make_protected_project(tmp_path)

    binding = protected_sample_binding(project, authorized_voice_root=voice_root)

    assert binding["take05_full_sha256"] == sha256_file(voice_root / "take05-full.wav")


def test_validation_accepts_a_complete_pack_with_literal_sha256_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid lowercase SHA-256 must not be mistaken for malformed input."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )

    receipt = validate_audition_pack(package, project_root=tmp_path)

    assert receipt["candidate_ids"] == ["candidate-a", "candidate-b", "candidate-c"]


def test_protected_binding_rehashes_the_actual_authorized_direct_take(
    tmp_path: Path,
) -> None:
    """Changing the external take05-full bytes must invalidate the audition binding."""
    project, voice_root = _make_protected_project(tmp_path)
    (voice_root / "take05-full.wav").write_bytes(b"tampered take")

    with pytest.raises(Qwen3Round2AuditionError, match="actual take05-full"):
        protected_sample_binding(project, authorized_voice_root=voice_root)


def test_protected_binding_rejects_a_missing_authorized_direct_take(tmp_path: Path) -> None:
    """A manifest hash alone cannot stand in for a missing source WAV."""
    project, voice_root = _make_protected_project(tmp_path)
    (voice_root / "take05-full.wav").unlink()

    with pytest.raises(Qwen3Round2AuditionError, match="actual take05-full"):
        protected_sample_binding(project, authorized_voice_root=voice_root)


def test_validation_rejects_a_different_script_even_when_all_candidates_share_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Using the approved sample transcript would violate the fixed blind-audition script."""
    package = _make_pack(tmp_path, tmp_path)
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))[
            "protected_sample_bindings"
        ]["before"],
    )
    wrong_text = "你有没有这样的一种感觉。吃完饭之后整个人就开始犯困。"
    wrong_hash = hashlib.sha256(wrong_text.encode("utf-8")).hexdigest()
    _rewrite_manifest(
        package,
        lambda value: (
            value["source"].update({"text": wrong_text, "text_sha256": wrong_hash}),
            [candidate.update({"text_sha256": wrong_hash}) for candidate in value["candidates"]],
        ),
    )

    with pytest.raises(Qwen3Round2AuditionError, match="audition text"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_requires_a_hashed_high_quality_mp3_for_every_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A WAV-only package would omit the portable audition deliverable required by the plan."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )
    _rewrite_manifest(package, lambda value: value["candidates"][0].pop("mp3_file"))

    with pytest.raises(Qwen3Round2AuditionError, match="MP3"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_rejects_a_low_bitrate_mp3_even_with_an_updated_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A low-bitrate replacement must not satisfy the plan's high-quality MP3 contract."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )
    candidate = manifest["candidates"][0]
    mp3 = package / candidate["mp3_file"]
    _run(
        "ffmpeg",
        "-y",
        "-i",
        str(package / candidate["file"]),
        "-b:a",
        "64k",
        str(mp3),
    )

    def record_low_bitrate(value: dict[str, object]) -> None:
        value["candidates"][0]["mp3_sha256"] = sha256_file(mp3)
        value["candidates"][0]["mp3_media"]["bit_rate"] = 64000

    _rewrite_manifest(package, record_low_bitrate)

    with pytest.raises(Qwen3Round2AuditionError, match="bitrate"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_recomputes_the_current_formal_sample_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Copying stale before/after receipts must not hide a modified formal sample."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    current = dict(manifest["protected_sample_bindings"]["before"])
    current["official_draft_sha256"] = "f" * 64
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding", lambda _: current
    )

    with pytest.raises(Qwen3Round2AuditionError, match="formal sample binding"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_rejects_an_unsubstantiated_voice_design_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calling candidate C a fallback without failure evidence would conceal a skipped attempt."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )

    def conceal_attempt(value: dict[str, object]) -> None:
        value["voice_design_attempt"] = {"status": "failed_and_fell_back"}
        candidate_c = value["candidates"][2]
        candidate_c.update(
                {
                    "generation_method": "generate_custom_voice",
                    "model": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
                    "model_revision": "0" * 40,
                    "voice_design_is_original": False,
                "voice_design_fallback": True,
            }
        )

    _rewrite_manifest(package, conceal_attempt)

    with pytest.raises(Qwen3Round2AuditionError, match="VoiceDesign failure evidence"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_requires_immutable_model_revisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Model names alone are mutable and cannot reproduce a blind-audition candidate."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )
    _rewrite_manifest(
        package, lambda value: value["model_source"].pop("custom_voice_revision")
    )

    with pytest.raises(Qwen3Round2AuditionError, match="model revision"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_requires_every_isolation_policy_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Omitting a no-reference/no-upload policy field must not silently pass."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )
    _rewrite_manifest(package, lambda value: value["policy"].pop("reference_audio_used", None))

    with pytest.raises(Qwen3Round2AuditionError, match="policy"):
        validate_audition_pack(package, project_root=tmp_path)


def test_validation_rejects_a_candidate_revision_not_bound_to_its_official_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A candidate cannot claim an arbitrary revision separate from its declared model."""
    package = _make_pack(tmp_path, tmp_path)
    manifest = json.loads((package / "manifest-v1.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "app.services.qwen3_round2_audition.protected_sample_binding",
        lambda _: manifest["protected_sample_bindings"]["before"],
    )
    _rewrite_manifest(package, lambda value: value["candidates"][0].update({"model_revision": "b" * 40}))

    with pytest.raises(Qwen3Round2AuditionError, match="candidate provenance"):
        validate_audition_pack(package, project_root=tmp_path)


def test_generation_rejects_output_outside_the_single_audition_directory_before_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A CLI override must not create new media beneath the protected formal sample."""
    module = _render_module()
    unauthorized = (
        module.PROJECT_ROOT
        / "09_泛健康日更"
        / "work"
        / "benchmark-replica-v1"
        / "sample-003-2p5d"
        / "qwen3-round2-review-escape"
    )
    assert not unauthorized.exists()
    monkeypatch.setattr(
        module,
        "protected_sample_binding",
        lambda _: pytest.fail("formal sample was read before the output policy gate"),
    )

    with pytest.raises(Qwen3Round2AuditionError, match="only permitted output"):
        module.build_auditions(output=unauthorized, model_root=module.MODEL_ROOT)

    assert not unauthorized.exists()


@pytest.mark.parametrize(
    "unauthorized_root",
    [Path(r"C:\AI\models\qwen3-tts"), Path(r"D:\AI\models\alternate-qwen3-tts")],
)
def test_generation_rejects_c_drive_and_noncanonical_model_roots_before_cache_setup(
    unauthorized_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Model/cache overrides must not move large artifacts outside the approved D drive root."""
    module = _render_module()
    monkeypatch.setattr(
        module,
        "_configure_cache",
        lambda _: pytest.fail("cache environment changed before the model-root policy gate"),
    )

    with pytest.raises(Qwen3Round2AuditionError, match=r"D:\\AI\\models\\qwen3-tts"):
        module.build_auditions(output=module.DEFAULT_OUTPUT, model_root=unauthorized_root)


def test_model_revision_comes_from_the_loaded_local_directory_not_cache_refs(
    tmp_path: Path,
) -> None:
    """A moving cache ref must not label different local weights with the wrong revision."""
    module = _render_module()
    model_name = "Qwen3-TTS-test-model"
    local_revision = "a" * 40
    _write_model_download_receipt(tmp_path / model_name, revision=local_revision)
    ref = tmp_path / "huggingface-cache" / f"models--Qwen--{model_name}" / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text("b" * 40, encoding="utf-8")

    assert module._model_revision(tmp_path, model_name) == local_revision


def test_model_revision_rejects_local_weights_that_do_not_match_download_metadata(
    tmp_path: Path,
) -> None:
    """Copied metadata must not authenticate modified weights loaded by from_pretrained."""
    module = _render_module()
    model_name = "Qwen3-TTS-test-model"
    _write_model_download_receipt(
        tmp_path / model_name, revision="a" * 40, model_bytes=b"tampered model"
    )
    ref = tmp_path / "huggingface-cache" / f"models--Qwen--{model_name}" / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text("a" * 40, encoding="utf-8")

    with pytest.raises(Qwen3Round2AuditionError, match="local model weight hash"):
        module._model_revision(tmp_path, model_name)
