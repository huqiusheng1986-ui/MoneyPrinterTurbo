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

## Fix round 1 — approval transition and integrity hardening

This section supersedes the earlier review-pack integrity and seven-card sample
descriptions where they differ.

### Findings resolved

- Added an explicit same-output `pending_human_review` to
  `draft_ready_for_human_review` transition. The pipeline verifies the complete
  pending pack first, accepts only an approval bound to that exact pending
  subject, renders in a sibling staging directory, records the transition, and
  atomically upgrades the destination. A Task 4 failure leaves every pending
  byte intact; unchanged pending reruns remain idempotent.
- Added canonical `review_subject_sha256` binding over the selected topic
  identity and abstract, public title and duration, ordered cards and claims,
  source URLs/titles/publish dates, source snapshot hashes, supporting passages,
  and claim mappings. Every approved evidence receipt must carry the exact hash;
  stale receipts are rejected in both existing and fresh output directories.
- Added `review-pack-manifest-v1.json`, a detached non-recursive SHA-256/byte
  seal for `review-pack-v1.json`. Resume now enforces the exact pack schema,
  review tasks, medical state, and publication flags, then verifies the exact
  artifact set and all hashes.
- Approved pack summaries are cross-bound to fixed internal paths, the artifact
  manifest, the Task 4 render receipt, and the actual MP4 bytes/metadata. The
  pack's draft path is never trusted as an input path. Artifact path resolution
  rejects traversal plus symlink or Windows reparse ancestors.
- Transition history is itself an artifact-bound document with exact transition
  fields and subject/request bindings; valid-looking resealed history tampering
  is rejected.
- Expanded originality receipts with the canonical rewrite-brief hash,
  normalized comparison-text hashes, algorithm name/version, and explicit
  thresholds so the decision can be independently audited.
- Added a human-review receipt template containing the mandatory
  `review_subject_sha256` field. Its all-zero value is a fail-closed placeholder,
  not an approval.
- Added a successful sanitized `wx_channel` import integration test while
  retaining the no-publish/no-MP4 pending boundary.

### Corrected real sample

- Regenerated `sample-001` as six atomic cards under the wholly original public
  title `秤上的突然变化先别急着下结论`.
- Rebound the food-digestion/gastrointestinal-content claim to Cleveland Clinic.
- Removed the glycogen claim rather than generalize the controlled refeeding
  evidence to ordinary daily fluctuations. The PMC5506524 evidence now supports
  only the narrower total-body-water observation.
- The regenerated pack is `pending_human_review`, uses
  `checked_by: codex-evidence-precheck`, contains the detached seal and subject
  hash, has `automatic_publishing: false`, and contains zero MP4 files.
- A second default CLI run returned `already_pending_human_review` without
  rewriting the output.

### TDD and verification

Representative RED failures captured before implementation included outer
approved summary mutations that did not raise (three cases), resealed transition
history tampering that did not raise, and the old default digestion/glycogen
bindings failing the corrected-evidence assertions. Each was made GREEN before
the full run.

Static verification after formatting:

```text
ruff check <eight affected source/test files>
All checks passed!

ruff format --check <eight affected source/test files>
8 files already formatted
```

Focused benchmark/rewrite/import/render/CLI suite:

```text
180 passed, 1 skipped, 10 warnings in 98.03s
```

Health/video/BGM regression suite:

```text
441 passed, 10 warnings, 70 subtests passed in 167.58s
```

Combined: 621 passed, 1 skipped, with 70 subtests. The warnings remain the
pre-existing Pydantic V2 class-config deprecations in `app/models/schema.py`.

### Remaining boundary

The software verifies receipt structure and exact subject/byte binding, but it
cannot independently establish a reviewer's identity or clinical credentials.
The production sample therefore remains pending until an explicit valid human
medical approval is supplied. No publishing or upload capability exists.

## Fix round 2 — closed nested schemas and immutable upgrade provenance

### Findings resolved

- Closed every structured review-pack summary schema. `selected_topic`,
  originality and medical receipt summaries, draft, Task 4 render receipt,
  transition summary, artifact rows, failure rows, and the top-level pack now
  require exact field sets and concrete value types. Resealed fields such as
  `human_approved: true` are rejected instead of ignored.
- Added the exact `review_lifecycle` state contract:
  - `pending_created` requires only the four canonical pending artifacts and no
    draft or transition.
  - `fresh_approved` requires render artifacts but forbids transition/prior-state
    artifacts.
  - `pending_upgrade` requires transition history and both preserved prior-state
    artifacts.
- A pending-to-approved upgrade now copies the exact prior
  `review-pack-v1.json` and its exact detached manifest bytes into fixed
  `prior-state/` artifact paths before rendering. Both are included in the
  current pack's artifact manifest.
- Transition history records and validates the fixed prior paths, SHA-256 values,
  byte counts, prior and approved request hashes, and approval review-subject
  hash. Verification measures the preserved bytes, validates the preserved
  detached manifest against the preserved pack, and validates the prior pending
  pack's exact state and nested receipt-to-artifact bindings.
- Deleting transition history and all of its artifact rows cannot relabel an
  upgraded output as fresh approval because `review_lifecycle` remains an exact
  mandatory state marker.
- Fresh approved outputs remain supported as a deliberately distinct state and
  contain neither transition history nor prior-state artifacts.

### Adversarial TDD record

The initial reviewer-probe run produced seven expected RED failures: extra
approval-like fields survived in two receipt summaries; upgrade history deletion
could erase provenance; a fresh approved pack accepted an orphan prior-state
artifact; arbitrary valid 64-hex prior hashes were not measured against old
bytes; and no preserved prior pack/manifest existed. Four already-secured draft,
render, selected-topic, and transition-summary probes passed.

After the first GREEN pass, a further test changed a nested receipt summary
inside the preserved prior pack while consistently resealing the prior manifest,
transition artifact, current pack, and detached current seal. It failed RED and
then passed after prior receipt summaries were cross-bound to the prior pack's
artifact rows. A final type-confusion probe demonstrated that Python considers
`true == 1`; `transition_count: true` was initially accepted, then rejected by
an explicit non-boolean integer check.

Final Task 5 focused verification:

```text
39 passed in 115.79s
```

Remaining benchmark catalog/rewrite/import/render/CLI regressions:

```text
154 passed, 1 skipped, 10 warnings in 50.65s
```

Combined final benchmark result: 193 passed, 1 skipped. The ten warnings are the
pre-existing Pydantic V2 class-config deprecations in `app/models/schema.py`.
Ruff check and formatting checks passed for both affected Python files.

### Real sample and boundary

The real `sample-001` was regenerated with `review_lifecycle:
pending_created`. Its detached manifest was regenerated for the new pack bytes;
it remains `pending_human_review`, `automatic_publishing: false`, and contains
zero MP4 files.

These hashes provide deterministic local integrity and cross-binding, not a
secret signature. A fully coordinated attacker able to rewrite every artifact,
every manifest, the lifecycle marker, and all detached roots is outside this
local-hash threat model. Reviewer identity/credentials still require external
human process and the production sample remains pending.

## Fix round 3 — externally anchored complete pending provenance

### Findings resolved

- Pending-to-approved receipts now use a separate exact six-field schema. In
  addition to the review subject, a human approval must name the exact pending
  request SHA-256 and detached pending review-pack SHA-256. The existing exact
  four-field schema remains valid only for a genuinely fresh approved output;
  the two upgrade anchors are an indivisible pair.
- The canonical rewrite brief, render brief, and medical evidence receipt all
  retain these anchors. Because the incoming authoring object is part of the
  canonical orchestration request, the current request SHA-256 also binds the
  approval receipt supplied to that run.
- An upgrade now preserves the exact pending bytes of all four canonical
  artifacts under fixed `prior-state/` paths: selection receipt, rewrite brief,
  originality receipt, and medical evidence receipt. These join the preserved
  pending pack and detached manifest as required current artifact rows.
- Transition history includes an exact, ordered `prior_canonical_artifacts`
  list. Verification cross-binds every row to the current artifact manifest,
  the actual preserved bytes, and the corresponding original artifact row in
  the sealed pending pack. The pending pack's nested originality and medical
  summaries remain cross-bound to those same rows.
- The verified prior request and prior review-pack hashes must match the
  external values carried by every approval receipt. Therefore a coordinated
  local rewrite/reseal of historical files fails unless the incoming approval
  receipt itself is also changed; changing that receipt changes the current
  request hash.
- Added a distinct upgrade approval template while retaining the original
  template for fresh approvals. No automated path creates or impersonates a
  human approval.

Recomputing the old request hash solely from the four canonical pending
artifacts is not possible under the current request schema: the request also
contains raw benchmark comparison inputs, source/import metadata, optional
voice/BGM/style bindings, and FPS. The required external approval anchor plus
the preserved detached pack seal is therefore the implemented fail-closed
boundary.

### Adversarial TDD and verification

RED first demonstrated that an unanchored four-field receipt could upgrade an
existing pending pack and that upgrade anchors could be reused in a fresh
directory. Further RED probes covered absence of the four historical canonical
files and a coordinated rewrite of the prior request/pack with locally resealed
history. All were made GREEN.

The final probes reject removal or byte mutation of each of the four preserved
canonical artifacts, altered prior request and review-pack values, modified
preserved pack/manifest bytes, partial anchor pairs, mixed/stale anchors, and
fresh/upgrade schema confusion. A failed upgrade still leaves the complete
pending directory byte-for-byte intact.

Static checks:

```text
ruff check <four affected Python files>
All checks passed!

ruff format <four affected Python files>
4 files left unchanged
```

Focused verification:

```text
test_benchmark_replica_pipeline.py + test_run_benchmark_replica_cli.py
51 passed in 177.70s

test_benchmark_rewrite.py
64 passed in 0.16s
```

Full benchmark catalog/import/rewrite/render/Task 4/Task 5 regression:

```text
210 passed, 1 skipped, 10 warnings in 230.44s
```

The ten warnings are the pre-existing Pydantic V2 class-config deprecations in
`app/models/schema.py`. The real production sample remains an unchanged
`pending_created` review pack with no MP4, publication, or upload action.

## Final branch audit — renderer boundary and wx source-copy containment

Two final P1 probes exposed cross-task assumptions rather than Task 5 pack
format defects.

- Task 4 no longer treats possession of a directly constructible
  `RewriteBrief` dataclass as proof of approval. The rewrite service now exposes
  `verify_approved_rewrite_brief`, which serializes and rebuilds the object
  through the single Task 2 parser, rechecking closed evidence/card/medical
  receipt schemas, source and supporting-passage hashes, forbidden public copy,
  review-subject equality, approved medical status, and a fresh originality
  receipt bound to the canonical rebuilt brief. Renderer entry points convert
  any failure to `CardRenderError` before creating output.
- A direct forged receipt whose recomputed subject matched six “建议停药” cards
  previously reached rendering; the RED probe now fails closed. A second probe
  proves that copying the bound topic title also fails the renderer's
  originality boundary. Normal approved render and Task 4 CLI paths remain
  covered by the full suite.
- Task 3 no longer promotes `description`, `desc`, or source-provided
  `abstract_topic` text into the sanitized `abstract_topic`. It creates a
  stable generic `wx-topic-<public-id-hash-prefix>` label and serializes only
  normalized comparison SHA-256 values for discarded source descriptions.
  Raw description bytes do not appear in the sanitized JSON.
- Task 5 feeds those hash-only comparison inputs into both topic selection and
  the final originality receipt. An exact normalized source-description copy in
  any public title/card is rejected even though the raw source text is absent.
  The comparison hashes remain visible in the auditable originality receipt.
- Removed the five unused exception bindings reported as F841 in the wx import
  module. The unrelated superseded archive script remains outside this task and
  current production checks.
- Corrected the SDD task-number interface ledger and marked all completed plan
  checkboxes. The Task 5 plan now records the controller's real pending-only
  sample ruling instead of the superseded unconditional-render wording.

TDD RED evidence consisted of two renderer `DID NOT RAISE` failures, raw
description text appearing in sanitized JSON, the missing hash-only comparison
API, and a pipeline run that incorrectly approved a copied description card.
All five probes were observed failing before implementation.

Core rewrite/import/renderer/pipeline verification:

```text
162 passed, 1 skipped, 10 warnings in 194.31s
```

Full benchmark catalog/import/rewrite/render/Task 4/Task 5 verification:

```text
215 passed, 1 skipped, 10 warnings in 239.26s
```

The ten warnings remain the pre-existing Pydantic V2 class-config deprecations.
The real sample remains `pending_created`, `automatic_publishing: false`, with
zero MP4 files and no publication/upload capability.

## Final branch audit fix round 2 — bounded wx substring fingerprints

The prior whole-description SHA-256 comparison was not sufficient: a copied
substring could not equal the hash of the longer source description. Strict RED
probes demonstrated the reviewer example, a public-title copy, and an NFKC
full-width variant being approved before this fix.

- Task 3 now discards raw `abstract_topic`, `description`, and `desc` text while
  producing a deterministic, sorted, deduplicated set of SHA-256 hashes over
  every contiguous 12-codepoint window. The shared normalizer applies Unicode
  NFKC, casefolding, and removal of whitespace, punctuation/separators,
  controls, format controls, and defined default-ignorable code points before
  measuring Python Unicode codepoints.
- Each input is capped at 4096 raw and normalized codepoints; the combined
  fingerprint set is capped at 4096 entries. Structured, oversized, malformed,
  duplicate, unsorted, and non-string fingerprint exchanges fail closed.
- Task 5 exact-validates the in-memory sanitized import before consuming its
  catalog. The originality gate intersects all 12-gram hashes from the public
  title and every ordered card claim with the source set. Any match rejects the
  brief. The receipt records only algorithm/version, counts, the canonical set
  binding and matching hashes; it does not contain discarded source text.
- Tests cover the exact Chinese reviewer substring, whole 12-codepoint copy,
  title copy, Unicode compatibility variants, text shorter than 12 normalized
  codepoints, deterministic ordering/deduplication, oversized/structured input,
  and five schema-tampering forms, including a non-iterable constructed field.

Verification after implementation and formatting:

```text
Focused rewrite/import/pipeline: 152 passed, 1 skipped in 182.26s
Full benchmark suite: 225 passed, 1 skipped, 10 warnings in 309.56s
Health/video/effects/BGM/web UI regressions: 284 passed, 70 subtests passed,
10 warnings in 29.79s
ruff check: all checks passed
ruff format --check: all files formatted
Additional direct exact-schema probe: 5 passed in 0.12s
```

The warnings are the pre-existing Pydantic V2 class-config deprecations. The
real sample was regenerated from an isolated staging directory and rerun
idempotently: six artifact hashes were unchanged, status is
`pending_human_review` / `pending_created`, `automatic_publishing` is false,
publication capability is `not_implemented`, and the sample contains zero MP4
files. No publication or upload action was added or executed.
