# Health Card Visual Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce five branded 9:16 knowledge-card video drafts from approved scripts using reusable generated illustration layers and deterministic text/data rendering.

**Architecture:** Define a versioned card manifest first, render text/data/background layers deterministically with Pillow/SVG, and accept generated illustrations only through an asset manifest with hashes and rights metadata. Compose card PNGs and a timing manifest before invoking the existing video/audio services.

**Tech Stack:** Python 3.11+, Pillow, SVG, MoviePy/FFmpeg, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-daily-health-trend-card-video-system-design.md`

## Global Constraints

- Output is 1080×1920, normally 35–70 seconds and at most 90 seconds.
- Each video uses 6–10 cards; each card expresses one claim.
- Generated images never contain final text, numbers, charts or medical measurements.
- Deep teal is the brand anchor; mint, amber and warning orange encode information level on a cream background.
- The system must not reproduce the benchmark account's identifying visual combination.
- Layer sources, hashes and rights notes remain traceable.

---

### Task 1: Define and validate the layered card contract

**Files:**
- Create: `app/services/health_card_manifest.py`
- Create: `test/services/test_health_card_manifest.py`
- Create: `09_泛健康日更/templates/health-card-manifest.template.json`

**Interfaces:**
- Consumes: `load_card_manifest(path: Path) -> CardEpisode`
- Produces: immutable `CardEpisode(content_id, version, voice_path, cards)` and `CardSpec(card_id, duration, headline, body, risk_level, layers)`

- [ ] **Step 1: Write contract tests**

```python
def test_manifest_requires_six_to_ten_cards_and_safe_duration(tmp_path):
    payload = valid_manifest(card_count=5)
    with pytest.raises(CardManifestError, match="card_count"):
        load_payload(payload, tmp_path)

def test_generated_layer_rejects_embedded_text_declaration(tmp_path):
    payload = valid_manifest()
    payload["cards"][0]["layers"][0]["contains_text"] = True
    with pytest.raises(CardManifestError, match="generated_text_forbidden"):
        load_payload(payload, tmp_path)
```

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest test/services/test_health_card_manifest.py -q`

Expected: FAIL because the module does not exist.

- [ ] **Step 3: Implement strict schema validation**

Allow only layer types `background`, `decoration`, `character`, `prop`, `emphasis`, `data`, `text`, `animation`. Require SHA-256 and rights note for raster assets; reject paths outside the episode asset root.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_card_manifest.py -q`

Expected: PASS.

```bash
git add app/services/health_card_manifest.py test/services/test_health_card_manifest.py 09_泛健康日更/templates/health-card-manifest.template.json
git commit -m "feat: define layered health card manifest"
```

### Task 2: Render deterministic branded cards

**Files:**
- Create: `app/services/health_card_renderer.py`
- Create: `test/services/test_health_card_renderer.py`
- Create: `09_泛健康日更/branding/生活节奏看得见/card-system-v01.json`

**Interfaces:**
- Consumes: `render_card(card: CardSpec, brand: BrandSystem, assets_root: Path, output: Path) -> RenderReceipt`
- Produces: 1080×1920 PNG and receipt containing input/output hashes and text boxes

- [ ] **Step 1: Add golden-geometry tests**

```python
receipt = render_card(CARD, BRAND, assets, output)
assert Image.open(output).size == (1080, 1920)
assert receipt.overflow_boxes == ()
assert receipt.palette == ("#102A2B", "#58E2AD", "#FFCC4D", "#FF7A63", "#F4F2E9")
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_health_card_renderer.py -q`

Expected: FAIL because renderer and brand JSON do not exist.

- [ ] **Step 3: Implement background, safe areas, typography and programmatic data primitives**

Expose `draw_signal_badge`, `draw_headline`, `draw_body`, `draw_bar`, `draw_line_chart` and `draw_source_note`. Clamp text by measured bounding boxes; never silently shrink below the brand minimum font size.

- [ ] **Step 4: Run tests and inspect one contact sheet**

Run: `pytest test/services/test_health_card_renderer.py -q`

Expected: PASS and test artifact contains six readable cards.

- [ ] **Step 5: Commit**

```bash
git add app/services/health_card_renderer.py test/services/test_health_card_renderer.py 09_泛健康日更/branding/生活节奏看得见/card-system-v01.json
git commit -m "feat: render branded health knowledge cards"
```

### Task 3: Assemble one card episode and a five-video batch

**Files:**
- Create: `09_泛健康日更/scripts/build_card_episode.py`
- Create: `test/services/test_build_card_episode_cli.py`
- Modify: `app/services/video.py`

**Interfaces:**
- Consumes: `--manifest`, `--output`; existing voice file and optional resolved BGM path
- Produces: `cards/*.png`, `timing-v1.json`, `draft.mp4`, `render-receipt-v1.json`

- [ ] **Step 1: Write a dry-run CLI test**

```python
result = run_cli("--manifest", manifest, "--output", out, "--dry-run")
assert result.returncode == 0
timing = json.loads((out / "timing-v1.json").read_text("utf-8"))
assert 35 <= timing["total_duration_seconds"] <= 90
assert len(timing["cards"]) == 6
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_build_card_episode_cli.py -q`

Expected: FAIL because the CLI does not exist.

- [ ] **Step 3: Implement deterministic image-clip assembly**

Create image clips in manifest order, apply only cut/fade/slow-scale transitions, attach voice, then call the existing safe BGM mixing path. A failed BGM mix must retain a voice-only draft and record a warning.

- [ ] **Step 4: Add batch isolation test**

Provide five manifests with the third invalid. Assert four output directories succeed and the batch report records only slot 3 as failed.

- [ ] **Step 5: Run and commit**

Run: `pytest test/services/test_build_card_episode_cli.py test/services/test_video.py -q`

Expected: PASS.

```bash
git add 09_泛健康日更/scripts/build_card_episode.py app/services/video.py test/services/test_build_card_episode_cli.py
git commit -m "feat: assemble health card video drafts"
```

