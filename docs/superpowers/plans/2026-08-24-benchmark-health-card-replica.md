# Benchmark Health Card Replica Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a compliant benchmark-topic-to-original-health-card-video pipeline and render one reviewable sample without publishing it.

**Architecture:** A benchmark catalog normalizes public topic metadata without storing media. A rewrite gate converts one selected abstract topic into an original card episode, then deterministic rendering and orchestration produce a voice-capable draft and audit pack. Existing health-content safety and video services remain authoritative.

**Tech Stack:** Python 3.11+, dataclasses/json, Pillow, MoviePy/FFmpeg, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-benchmark-health-card-replica-design.md`

## Global Constraints

- Never download or reuse benchmark media, scripts, illustrations, audio, music, account name or identifying visual combination.
- Output is 1080×1920, 6–10 cards and normally 35–70 seconds.
- Medical red-risk topics cannot enter production.
- Every external asset needs a hash and rights note.
- `automatic_publishing` is always `false`; no upload or publish interface may be added.

---

### Task 1: Benchmark topic catalog

**Files:**
- Create: `app/services/benchmark_topic_catalog.py`
- Create: `test/services/test_benchmark_topic_catalog.py`
- Create: `09_泛健康日更/templates/benchmark-topic-catalog.template.json`
- Create: `09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v1.json`

**Interfaces:**
- Produces: `load_benchmark_catalog(path: Path) -> BenchmarkCatalog`
- Produces: `rank_topics(catalog: BenchmarkCatalog) -> tuple[BenchmarkTopic, ...]`

- [ ] Write failing tests proving schema validation, source timestamps, normalized-title deduplication, numeric public-performance ordering, media URL rejection and red-risk filtering.
- [ ] Run `pytest test/services/test_benchmark_topic_catalog.py -q` and confirm failures are caused by the missing module.
- [ ] Implement immutable catalog types, validation and deterministic ranking. The stored seed catalog contains only the publicly observed title, duration, public count, abstract topic, source label and observation timestamp.
- [ ] Run the test file and commit with `feat: add benchmark topic catalog`.

### Task 2: Original rewrite and safety gate

**Files:**
- Create: `app/services/benchmark_rewrite.py`
- Create: `test/services/test_benchmark_rewrite.py`
- Create: `09_泛健康日更/templates/benchmark-rewrite-brief.template.json`

**Interfaces:**
- Consumes: `BenchmarkTopic`
- Produces: `build_rewrite_brief(topic, evidence, cards) -> RewriteBrief`
- Produces: `validate_originality(brief, benchmark_texts) -> OriginalityReceipt`

- [ ] Write failing tests for 6–10 single-claim cards, 35–70 second target duration, source/evidence requirements, normalized title overlap, long common substrings, medication/diagnosis/guaranteed-result phrases and prohibition of the benchmark account name in public output.
- [ ] Run `pytest test/services/test_benchmark_rewrite.py -q` and observe the intended failures.
- [ ] Implement minimal rewrite types and fail-closed safety/originality validation, reusing existing health-content forbidden-expression policy where available.
- [ ] Run tests and commit with `feat: gate benchmark topic rewrites`.

### Task 3: Replica-style original card rendering and episode assembly

**Files:**
- Create: `app/services/benchmark_card_renderer.py`
- Create: `test/services/test_benchmark_card_renderer.py`
- Create: `09_泛健康日更/branding/生活节奏看得见/benchmark-replica-card-v1.json`
- Create: `09_泛健康日更/scripts/build_benchmark_episode.py`
- Create: `test/services/test_build_benchmark_episode_cli.py`

**Interfaces:**
- Consumes: approved `RewriteBrief`, optional voice and BGM paths
- Produces: `cards/*.png`, `timing-v1.json`, `draft.mp4`, `render-receipt-v1.json`

- [ ] Write failing geometry and CLI dry-run tests asserting 1080×1920 output, safe text boxes, original palette, 6–10 ordered cards, 35–70 second timing and voice-only fallback.
- [ ] Run both new test files and verify expected failures.
- [ ] Implement deterministic Pillow cards using a cream textured background, deep-teal headings and original accent geometry. Do not render benchmark branding; do not accept benchmark raster assets. Assemble image clips through the existing video stack, allowing only cut/fade/slow-scale transitions.
- [ ] Run both new test files plus `test/services/test_video.py` and commit with `feat: render benchmark-style original card episodes`.

### Task 4: Review pack, idempotent orchestration and sample

**Files:**
- Create: `app/services/benchmark_replica_pipeline.py`
- Create: `test/services/test_benchmark_replica_pipeline.py`
- Create: `09_泛健康日更/scripts/run_benchmark_replica.py`
- Create: `test/services/test_run_benchmark_replica_cli.py`
- Generate: `09_泛健康日更/work/benchmark-replica-v1/sample-001/`

**Interfaces:**
- Consumes: catalog, approved evidence, optional local voice/BGM
- Produces: sample artifacts and `review-pack-v1.json`

- [ ] Write failing tests for highest-ranked safe selection, red-topic exclusion, independent failure recording, resumable/idempotent reruns, artifact hashes, originality receipt, medical evidence receipt and a hard-coded false publication flag.
- [ ] Run the two new test files and verify expected failures.
- [ ] Implement the orchestrator and CLI. Generate an original 6–8 card script for the default topic “体重突然上涨是否等于长胖”, render a draft with available local capabilities, and fall back to a silent or voice-only MP4 when optional audio is unavailable.
- [ ] Run all benchmark tests plus existing health/video/BGM tests; inspect the review pack, PNG dimensions and MP4 metadata; commit with `feat: build benchmark replica sample pipeline`.
