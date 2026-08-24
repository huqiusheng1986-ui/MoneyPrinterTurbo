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
