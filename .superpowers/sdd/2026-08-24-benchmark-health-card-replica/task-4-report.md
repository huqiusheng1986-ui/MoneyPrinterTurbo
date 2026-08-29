# Task 4 — Original card rendering and episode assembly

## Delivered

- Added `app/services/benchmark_card_renderer.py` for deterministic 1080×1920 Pillow card rendering, timing plans, optional-audio probing/fallback, and MoviePy episode assembly.
- Added the closed style file `09_泛健康日更/branding/生活节奏看得见/benchmark-replica-card-v1.json` with a new cream/deep-teal/coral/mustard/sage palette, generated seeded speckles, and original orbit/ribbon geometry. The schema accepts no raster, paper-texture, URL, or asset-path field.
- Added `09_泛健康日更/scripts/build_benchmark_episode.py` with dry-run and real-render modes. It reconstructs the input through Task 2's `build_rewrite_brief`, then separately requires approved human medical-review receipts before rendering.
- Outputs are `cards/card-XX.png`, `timing-v1.json`, optional `draft.mp4`, and `render-receipt-v1.json`. The receipt records dimensions, ordered card hashes, palette, transitions, audio fallback state, and `benchmark_assets_used: false`; it does not retain evidence snapshots or benchmark text/media.
- Episode transitions are closed to `cut`, `fade`, and `slow_scale`. Video encoding reuses the existing project codec probing/fallback and video-effect stack.
- Optional voice/BGM requires an `original` or `licensed` declaration explicitly confirming it is not benchmark media. Missing or undecodable BGM falls back to voice-only when voice is usable, otherwise silent output; missing audio never blocks card generation.

## TDD evidence

1. RED: both required tests were written before production files. The focused command failed during collection with the expected `ModuleNotFoundError: No module named 'app.services.benchmark_card_renderer'`.
2. GREEN: after the minimal renderer/style/CLI implementation, the two focused files passed: `4 passed in 5.37s`.
3. The geometry test checks exact 1080×1920 PNGs, deterministic SHA-256 across independent output directories, literal original palette colors, ordered claims/sequences, and every actual Pillow text bounding box inside `(80, 100, 1000, 1780)`.
4. The timing and CLI tests check six ordered cards, exact 50-second boundaries within the 35–70 second contract, only allowed transitions, dry-run artifacts, no dry-run MP4, and unavailable-BGM → voice-only fallback with the voice hash preserved.

## Verification

```text
python -m pytest test/services/test_benchmark_card_renderer.py \
  test/services/test_build_benchmark_episode_cli.py \
  test/services/test_video.py -q --basetemp .tmp/pytest-task4-regression

45 passed, 10 subtests passed in 9.65s
```

The 10 warnings are pre-existing Pydantic v2 class-config deprecations from `app/models/schema.py`; the new files add no warning. Focused Ruff checks passed, `git diff --check` passed, and both production modules compile.

The real CLI path was also exercised at 1 fps to keep the smoke test small while retaining the full contract duration. One silent render and a second unavailable-BGM/valid-voice render were independently reopened as 1080×1920, 50.0 seconds, 1 fps. The second MP4 retained an audio stream and its receipt reported `voice_only` with BGM `unavailable`. Formal CLI defaults remain 24 fps.

## Visual inspection

- Contact sheet: `.superpowers/sdd/2026-08-24-benchmark-health-card-replica/task-4-contact-sheet.png`
- Six cards were visually checked for order, hierarchy, legibility, safe margins, generated texture, and the three-color accent cycle.
- No benchmark brand name, raster, paper texture, script, audio, or music appears in the rendered artifacts.

## Independent review / remaining limits

- A filesystem path cannot prove copyright provenance. The CLI therefore records a caller declaration and content hash, but that declaration is not a rights audit. The upstream sanitized-import boundary still matters because it does not retain benchmark media for this renderer to consume.
- The CLI intentionally refuses a pre-existing output directory to prevent accidental overwrite. A failed render can leave a partial new directory for inspection; retrying requires choosing a new output path or explicitly removing the failed output.
- The smoke render verifies the actual encoder path at low fps, not final-motion quality at the default 24 fps. The deterministic cards and timing are identical; only temporal sampling differs.

## Fix round 1 — provenance, byte binding, atomic publish, and draft verification

The first two remaining-limit bullets above describe the initial implementation and are superseded by this fix round.

### Root causes

- The original audio interface accepted a bare rights string and hashed a source path, but later encoded that same mutable path. It could neither prove approved provenance nor bind the bytes actually passed to MoviePy.
- Audio fallback caught only BGM construction errors. Lazy decode/mux/encode failures escaped, and voice failure had no silent retry.
- The CLI rendered directly into the final directory, so a mid-render failure left partial output. Existing output was rejected without distinguishing a complete idempotent result from a partial directory.
- `draft.mp4` was represented only by its filename. Resolution, actual duration, fps, codec, byte size, SHA-256, and audio-stream presence were not measured back from the encoded file.
- Assembly trusted most of the timing/card objects after only a count check, leaving ordering, file bytes, dimensions, finite contiguous timing, and during-encode mutation unguarded.

### Changes

- Audio now requires an `approved-audio-asset-v1` manifest with expected SHA-256, rights basis, provenance identifier, explicit `benchmark_source: false`, the exact render purpose, approval status, and approver. Missing/mismatched manifests and benchmark/reference quarantine paths fail closed.
- Verified source bytes are copied once into a private staging directory while hashing; only that staged copy is probed and encoded. Source mutation after planning cannot alter the encoded bytes.
- Assembly uses isolated attempt files. A combined/BGM attempt failure retries without BGM; a voice-only failure retries silent. Each attempt is fully encoded, probed, checked for expected audio-stream presence, and removed on failure. The effective audio mode, used flags, runtime-failed statuses, and warnings enter the final receipt.
- Cards, image dimensions/SHA-256, ordered timing file bindings, positive finite contiguous boundaries, allowed transitions, exact 35–70 second total, staged audio hashes, and an input fingerprint are validated before and after encoding.
- MP4 validation reopens the real file through the existing video stack and records SHA-256, bytes, 1080×1920 dimensions, measured duration, fps, codec when available, and audio-stream presence. Actual duration must itself remain inside 35–70 seconds in addition to matching the requested duration within frame tolerance.
- The CLI builds in a uniquely named sibling staging directory, validates every published card/timing/draft binding, removes private audio, writes the complete receipt last, validates the staged result, and atomically renames it. Failure removes only the verified staging directory and leaves no destination. A complete matching destination is returned as `already_complete`; partial, corrupt, or request-mismatched output is preserved and rejected with an actionable error.
- `benchmark_assets_used: false` is now emitted only when every requested audio input has an approved non-benchmark provenance receipt and the closed original card style is in force; the receipt also records `benchmark_asset_provenance_verified: true`.

### TDD evidence

- RED A: importing the wished-for invariant validator failed; GREEN added receipt-bound private audio staging, 6/10-card boundaries, quarantine rejection, staged-source mutation protection, and pre-encode card/timing validation (`11 passed`).
- RED B: a real 35-second encode returned no draft binding; GREEN added measured draft receipts and real SHA/dimension/duration/fps assertions.
- RED C: two simulated lazy writer failures aborted on the first call; GREEN retried combined → voice-only → silent, produced a real silent MP4 on the third attempt, removed attempt files, and recorded both fallback warnings.
- RED D: all four CLI atomic/provenance cases failed against the direct-write/bare-rights implementation; GREEN passed dry-run publication, mismatch cleanup, partial-output preservation, real-render draft binding, and idempotent repeat.
- RED E: a real 34-second MP4 was admitted by the one-frame tolerance; GREEN rejects measured duration outside the 35–70 second contract.
- RED F: a complete-output receipt with a false card count was accepted idempotently; GREEN cross-validates receipt, timing, card bytes/dimensions, audio used flags, and draft probe data.
- RED G: a real voice-only MP4 had no audio-presence binding; GREEN records `has_audio` and requires it to agree with the effective audio mode.
- RED H: an otherwise complete destination was accepted after its nested audio provenance flag or staged-byte SHA was corrupted; GREEN now revalidates every asset's receipt hash, rights basis, provenance ID, non-benchmark flag, allowed purpose, status, duration, and byte hash before idempotent reuse. The same audit also rejects non-finite timing values.

### Fix-round verification

```text
python -m ruff format --check app/services/benchmark_card_renderer.py \
  09_泛健康日更/scripts/build_benchmark_episode.py \
  test/services/test_benchmark_card_renderer.py \
  test/services/test_build_benchmark_episode_cli.py
python -m ruff check <same four files>
python -m py_compile <same four Python files>
python -m pytest test/services/test_benchmark_card_renderer.py \
  test/services/test_build_benchmark_episode_cli.py \
  test/services/test_video.py -q

59 passed, 10 subtests passed in 35.55s
```

The 10 warnings remain the pre-existing Pydantic v2 class-config deprecations in `app/models/schema.py`; this fix round did not modify that unrelated schema.

### Remaining trust boundary

The approved asset manifest is a local organizational approval record, not a cryptographic signature from a rights authority. Byte hashes, quarantine rejection, private staging, purpose restriction, and recorded approver/provenance make the decision auditable and immutable during this render, but the truthfulness of the approval record remains an upstream governance responsibility.

## Fix round 2 — current-manifest cross-binding and corrupt receipt handling

### Verified findings

- The round-1 idempotency audit rejected malformed hashes and invalid enum-like values, but a nested audio field could be replaced with a different well-formed SHA-256, allowed rights basis, or non-empty provenance value. The top-level request hash still matched because the current external manifest was unchanged.
- `approved_by` was validated while loading the external manifest but discarded before the immutable audio plan and final audit receipt.
- Existing real output accessed `draft["fps"]` before validating the draft receipt structure. A missing or type-invalid value escaped as `KeyError`/`ValueError` instead of a `CardRenderError`.

### Changes

- `AudioAssetPlan` and its serialized audit payload now retain `asset_kind` and `approved_by` alongside receipt SHA-256, staged/effective asset SHA-256, rights basis, provenance ID, purpose, and the explicit non-benchmark flag.
- Before returning `already_complete`, the CLI re-plans the current requested audio inside an automatically removed private sibling audit directory. It revalidates the current manifests and source bytes, then cross-compares every immutable nested audio audit field with the published receipt. Runtime fallback may change only the effective status/mode; it cannot change the approved identity or byte binding.
- The same cross-binding runs against the just-built staging result before atomic publication.
- Draft receipt validation now uses an exact field set and strict types/ranges before calling the real MP4 probe. Missing/invalid fps, duration, resolution, size, codec, hash, or audio-presence metadata produces an actionable `CardRenderError`; the existing destination and MP4 bytes remain untouched.
- Real probe coverage now includes the inclusive 70.0-second upper boundary while retaining real 34-second rejection and 35-second acceptance.

### TDD evidence

- RED I: the serialized voice audit lacked `asset_kind`/`approved_by`, and all six well-formed substitutions (receipt SHA, asset SHA, allowed alternate rights basis, provenance ID, approver, and asset kind) incorrectly returned `already_complete`. GREEN persists the missing audit fields and binds all immutable values to a newly validated current audio plan. Purpose and benchmark-source adversarial cases are also retained explicitly.
- RED J: removing `draft.fps` produced process exit 1 with a raw `KeyError` traceback. GREEN converts missing and type-invalid fps/duration/resolution metadata to exit 3 with a structured error and preserves the destination.
- RED K: a floating-point width of `1080.0` compared equal to integer `1080`; GREEN requires strict non-boolean integers for encoded width and height.
- Boundary characterization: a real 70-second, 1080×1920, 1-fps MP4 passed the existing inclusive contract. The real 34-second rejection and real 35-second assembly acceptance remain covered.

### Fix-round-2 verification

```text
python -m ruff format --check app/services/benchmark_card_renderer.py \
  09_泛健康日更/scripts/build_benchmark_episode.py \
  test/services/test_benchmark_card_renderer.py \
  test/services/test_build_benchmark_episode_cli.py
python -m ruff check <same four files>
python -m py_compile <same four Python files>
python -m pytest test/services/test_benchmark_card_renderer.py \
  test/services/test_build_benchmark_episode_cli.py \
  test/services/test_video.py -q

68 passed, 10 subtests passed in 57.20s
```

The only warnings are the existing Pydantic v2 class-config deprecations in `app/models/schema.py`; the unrelated schema remains untouched.
