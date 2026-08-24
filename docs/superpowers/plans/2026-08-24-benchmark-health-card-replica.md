# Benchmark Health Card Replica Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a compliant benchmark-topic-to-original-health-card-video pipeline and render one reviewable sample without publishing it.

**Architecture:** A benchmark catalog normalizes public topic metadata without storing media. A rewrite gate converts one selected abstract topic into an original card episode, then deterministic rendering and orchestration produce a voice-capable draft and audit pack. Existing health-content safety and video services remain authoritative.

**Tech Stack:** Python 3.11+, dataclasses/json, Pillow, MoviePy/FFmpeg, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-benchmark-health-card-replica-design.md`

## Global Constraints

- The pipeline never downloads benchmark media and never reuses benchmark media, scripts, illustrations, audio, music, account name or identifying visual combination; user-provided local reference files may be hashed for structural analysis only and remain outside publishable assets.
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

- [x] Write failing tests proving schema validation, source timestamps, normalized-title deduplication, numeric public-performance ordering, media URL rejection and red-risk filtering.
- [x] Run `pytest test/services/test_benchmark_topic_catalog.py -q` and confirm failures are caused by the missing module.
- [x] Implement immutable catalog types, validation and deterministic ranking. The stored seed catalog contains only the publicly observed title, duration, public count, abstract topic, source label and observation timestamp.
- [x] Run the test file and commit with `feat: add benchmark topic catalog`.

### Task 2: Original rewrite and safety gate

**Files:**
- Create: `app/services/benchmark_rewrite.py`
- Create: `test/services/test_benchmark_rewrite.py`
- Create: `09_泛健康日更/templates/benchmark-rewrite-brief.template.json`

**Interfaces:**
- Consumes: `BenchmarkTopic`
- Produces: `build_rewrite_brief(topic, evidence, cards) -> RewriteBrief`
- Produces: `validate_originality(brief, benchmark_texts) -> OriginalityReceipt`

- [x] Write failing tests for 6–10 single-claim cards, 35–70 second target duration, source/evidence requirements, normalized title overlap, long common substrings, medication/diagnosis/guaranteed-result phrases and prohibition of the benchmark account name in public output.
- [x] Run `pytest test/services/test_benchmark_rewrite.py -q` and observe the intended failures.
- [x] Implement minimal rewrite types and fail-closed safety/originality validation, reusing existing health-content forbidden-expression policy where available.
- [x] Run tests and commit with `feat: gate benchmark topic rewrites`.

### Task 3: Sanitized wx_channel export adapter

**Files:**
- Create: `app/services/wx_channel_benchmark_import.py`
- Create: `test/services/test_wx_channel_benchmark_import.py`
- Create: `09_泛健康日更/templates/wx-channel-import-policy-v1.json`

**Interfaces:**
- Consumes: an explicit local `wx_channel` JSON or CSV export path
- Produces: `import_wx_channel_export(path: Path) -> SanitizedBenchmarkImport`

- [x] Write failing tests for standard JSON/CSV records, stable hashed public IDs, duplicate removal, comment aggregate counts and local reference SHA-256.
- [x] Add adversarial failing tests proving that `url`, `key`, `decryptorPrefix`, cookies, authorization headers, device/account binding data and raw commenter identifiers never appear in serialized output or logs; path escapes and live HTTP/Hub endpoints are rejected.
- [x] Run `pytest test/services/test_wx_channel_benchmark_import.py -q` and verify the failures are caused by the missing adapter.
- [x] Implement an offline-only parser and strict allow-list serializer. Do not install, launch or call `wx_channel`; do not retain raw media bytes. Convert imported records into Task 1 catalog candidates after Task 1 validation.
- [x] Run the focused test plus catalog and health-content regressions; commit with `feat: import sanitized wx channel exports`.

### Task 4: Replica-style original card rendering and episode assembly

**Files:**
- Create: `app/services/benchmark_card_renderer.py`
- Create: `test/services/test_benchmark_card_renderer.py`
- Create: `09_泛健康日更/branding/生活节奏看得见/benchmark-replica-card-v1.json`
- Create: `09_泛健康日更/scripts/build_benchmark_episode.py`
- Create: `test/services/test_build_benchmark_episode_cli.py`

**Interfaces:**
- Consumes: approved `RewriteBrief`, optional voice and BGM paths
- Produces: `cards/*.png`, `timing-v1.json`, `draft.mp4`, `render-receipt-v1.json`

- [x] Write failing geometry and CLI dry-run tests asserting 1080×1920 output, safe text boxes, original palette, 6–10 ordered cards, 35–70 second timing and voice-only fallback.
- [x] Run both new test files and verify expected failures.
- [x] Implement deterministic Pillow cards using a cream textured background, deep-teal headings and original accent geometry. Do not render benchmark branding; do not accept benchmark raster assets. Assemble image clips through the existing video stack, allowing only cut/fade/slow-scale transitions.
- [x] Run both new test files plus `test/services/test_video.py` and commit with `feat: render benchmark-style original card episodes`.

### Task 5: Review pack, idempotent orchestration and sample

**Files:**
- Create: `app/services/benchmark_replica_pipeline.py`
- Create: `test/services/test_benchmark_replica_pipeline.py`
- Create: `09_泛健康日更/scripts/run_benchmark_replica.py`
- Create: `test/services/test_run_benchmark_replica_cli.py`
- Generate: `09_泛健康日更/work/benchmark-replica-v1/sample-001/`

**Interfaces:**
- Consumes: catalog or sanitized `wx_channel` import, approved evidence, optional local voice/BGM
- Produces: sample artifacts and `review-pack-v1.json`

- [x] Write failing tests for highest-ranked safe selection, red-topic exclusion, independent failure recording, resumable/idempotent reruns, artifact hashes, originality receipt, medical evidence receipt and a hard-coded false publication flag.
- [x] Run the two new test files and verify expected failures.
- [x] Implement the orchestrator and CLI. Generate an original 6–8 card pending review pack for the default abstract topic “短期体重上涨不等于脂肪增加”; stop before MP4 unless an explicit valid human medical approval receipt is supplied. Optional audio may fall back only inside an approved render path.
- [x] Run all benchmark tests plus existing health/video/BGM tests; inspect the pending review pack and confirm the real sample contains no MP4; commit with `feat: build benchmark replica sample pipeline`.
