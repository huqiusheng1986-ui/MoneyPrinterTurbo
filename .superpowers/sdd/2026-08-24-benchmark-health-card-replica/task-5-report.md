# Task 5 report — review pack, idempotent orchestration and sample

## Result

Implemented a fail-closed Task 5 orchestrator and CLI. The real sample is an
evidence-backed `pending_human_review` package and deliberately contains no PNG
or MP4 render. A draft is delegated to the existing Task 4 renderer only when
every evidence record carries an explicit, structurally valid human medical
approval receipt. There is no upload or publish operation, and every review
pack hard-codes `automatic_publishing: false` plus
`publication_capability: not_implemented`.

## Files

- Added `app/services/benchmark_replica_pipeline.py`.
- Added `09_泛健康日更/scripts/run_benchmark_replica.py`.
- Added `test/services/test_benchmark_replica_pipeline.py`.
- Added `test/services/test_run_benchmark_replica_cli.py`.
- Added a narrow `.gitattributes` LF rule for the SHA-256-bound sample JSON so
  Windows checkout conversion cannot invalidate its recorded bytes.
- Generated `09_泛健康日更/work/benchmark-replica-v1/sample-001/`:
  - `selection-receipt-v1.json`
  - `rewrite-brief-v1.json`
  - `originality-receipt-v1.json`
  - `medical-evidence-receipt-v1.json`
  - `review-pack-v1.json`

The pre-existing untracked `.tmp/` test/runtime directory was not added or
modified for delivery.

## Behavior delivered

- Accepts either a validated `BenchmarkCatalog` or a sanitized
  `SanitizedBenchmarkImport`; the CLI exposes mutually exclusive `--catalog`
  and `--wx-import` inputs.
- Uses deterministic highest-public-metric safe ordering in the ordinary path,
  excludes recomputed red-risk topics, and records each failed candidate before
  continuing to the next candidate.
- Separately discloses an explicit preferred safe-topic selection. The real
  sample is correctly labelled `explicit_preferred_safe_topic`, because the
  controller pinned `短期体重上涨不等于脂肪增加`; it is not falsely described as
  the automatic metric winner.
- Builds a canonical RewriteBrief, validates originality against the benchmark
  title material, and emits claim-to-evidence bindings with claim, supporting
  passage and source snapshot SHA-256 values.
- Produces an atomic destination. A matching complete destination is verified
  and returned as `already_*`; incomplete, altered or semantically inconsistent
  output is never overwritten.
- Cross-binds the review summary to canonical selection, rewrite, originality
  and medical evidence documents. Tests cover changed summary text, removed
  required receipts, artifact tampering and relabelling pending evidence as
  draft-ready.
- Binds every produced artifact except `review-pack-v1.json` itself, whose hash
  is explicitly excluded to avoid a recursive self-hash. The pack is instead
  semantically and hash-cross-validated against all canonical artifacts.
- Approved inputs are sent through the real Task 4 CLI, inheriting its atomic
  card/render receipt checks and silent/voice/BGM fallback behavior. Existing
  Task 4 verification is rerun on an idempotent approved resume.

## Real sample

- Abstract topic: `短期体重上涨不等于脂肪增加`.
- Original public title: `秤上的突然变化先别急着下结论`.
- Seven original single-claim cards; target duration is 49 seconds after future
  approval.
- Evidence 1: Cleveland Clinic, *7 Possible Reasons Why Your Weight
  Fluctuates*, 2024-07-26,
  `https://health.clevelandclinic.org/weight-fluctuations`.
- Evidence 2: Bhutani et al., *Composition of two-week change in body weight
  under unrestricted free-living conditions*, published online 2017-07-04,
  `https://pmc.ncbi.nlm.nih.gov/articles/PMC5506524/`.
- The paper date was independently checked against NCBI ESummary metadata
  (PMCID PMC5506524) and Crossref DOI metadata (`10.14814/phy2.13336`); Crossref
  records `published-online: 2017-07-04`.
- Evidence notes are concise Chinese paraphrases, not copied page text.
- `checked_by` is `codex-evidence-precheck` on both sources and on the aggregate
  evidence receipt.
- Medical evidence remains `pending`; no human reviewer identity or approval is
  invented.
- Fresh sample inspection: `pending_human_review`, 7 cards, 4 bound artifacts,
  all hashes valid, `draft: null`, zero MP4 files, originality precheck approved,
  and `automatic_publishing: false`.
- A second CLI run returned `already_pending_human_review` without rewriting
  output.

## TDD record

Initial RED:

```text
pytest test/services/test_benchmark_replica_pipeline.py \
       test/services/test_run_benchmark_replica_cli.py -q
ERROR: ModuleNotFoundError: app.services.benchmark_replica_pipeline
```

The repository-local worktree environment lacked Pillow, so verification used
the existing fully provisioned project virtual environment at the main checkout;
no dependency was downloaded or installed.

Initial GREEN:

```text
7 passed in 7.87s
```

Self-review added three additional RED/GREEN hardening cycles:

1. Editing only the review-pack title initially survived resume; canonical
   summary binding made the regression pass.
2. Removing a required receipt and its manifest row initially survived resume;
   a required artifact-set check made the regression pass.
3. Relabelling a pending pack as draft-ready initially survived resume; medical
   receipt/status binding made the regression pass.
4. A preferred lower-ranked topic was initially mislabeled as the metric winner;
   the selection receipt now distinguishes explicit preference.

Final Task 5 focused result is covered in the final regression count below.

## Final verification

Static checks:

```text
ruff check <four Task 5 source/test files>
All checks passed!

ruff format --check <four Task 5 source/test files>
4 files already formatted
```

Required benchmark + health + video + BGM regression set:

```text
604 passed, 1 skipped, 10 warnings, 70 subtests passed in 225.54s
```

The ten warnings are pre-existing Pydantic V2 class-config deprecation warnings
from `app/models/schema.py`; there were no test failures.

Synthetic approved fixture media inspection:

```text
PNG: 1080 x 1920, RGB
MP4: H.264, 1080 x 1920, 35.000000 seconds, 1 fps
```

This fixture is labelled `SYNTHETIC-TEST-ONLY` and exists only in pytest's
temporary directory. It proves the Task 4 render path without asserting that a
human medically approved the real sample.

## Remaining concerns and boundaries

- Software can validate receipt structure, chronology and byte bindings, but it
  cannot prove that a named reviewer is a real licensed human. Production still
  depends on an honest, explicit human medical-review receipt.
- The benchmark `public_metric` remains an opaque public number; the pipeline
  ranks it but does not claim it means views, likes or engagement quality.
- The real delivery intentionally stops before rendering. Therefore real PNG and
  MP4 inspection is impossible until a valid human approval receipt is supplied;
  only the clearly synthetic test fixture was rendered and inspected.
- No publish/upload behavior was added.
