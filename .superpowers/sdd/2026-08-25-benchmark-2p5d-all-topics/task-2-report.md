# Task 2 report — complete topic catalog and risk gate

## Status

Completed after five independent-review remediation rounds and the 2026-08-26 public-UI catalog refresh. The seed is explicitly incomplete: it contains 88 unique observed public titles, the search index displayed 88 videos, and the account page separately displayed 79 original contents. These UI claims remain observational rather than authenticated completeness proof.

## Files

- `app/services/benchmark_complete_topic_catalog.py`
- `09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json`
- `test/services/test_benchmark_complete_topic_catalog.py`
- `test/fixtures/wx_channel/duplicate-titles.json`

## Behavior

- Adds the versioned `benchmark-complete-topic-catalog-v2` exchange. It has only public raw titles, deterministic normalized titles, allow-listed sanitized evidence, separate search-index and original-content count claims, completeness fields, and duplicate-merge audit entries. The schema has no fields for media, transcripts, scripts, cover images, credentials, account assets, or URLs.
- Reuses Task 1's local, read-only `import_wx_channel_topic_export()` projection through `build_catalog_from_topic_import()` and `from-import` CLI. It never launches or contacts wx_channel.
- `collected_count` is validated against the unique retained topics. `is_complete` additionally requires a nonzero exact search-index/collected match, every topic to be an `imported_record`, complete local-import provenance (`source_file`, SHA-256, export format, and nonempty positive source rows), and no source row reused across claimed topics. Seed observations and minimal evidence can never prove completion.
- Deterministically classifies drug/dose and guaranteed-effect language as red, and rapid loss, fasting, metabolic-consumption, and seasonal "golden period" claims as yellow after NFKC, whitespace, punctuation, combining-mark, and invisible-character normalization. The production gate always blocks red. Yellow is permanently blocked in this pipeline because there is no independently verifiable approval trust root.
- Duplicate audits must point to an existing target with the same normalized title and carry independently verifiable local-import row provenance.
- Validates original-adjacent rewrite records against the loaded catalog. Each needs an existing source ID, a non-copy title, substantive rewrite angle/rationale, structured audience/problem, outline, and treatment differences, and the seven explicit prohibited similarities: scripts, structure, wording, thumbnails, characters, brand identity, and media. The production gate requires this bound rewrite record.
- Approval IDs and any local approval records are audit-only. The gate does not read a project-owned reviewer registry, ordinary SHA-256 checksum, name, or fingerprint to authorize yellow content: none establishes an external trust root. Yellow returns `yellow_external_verifiable_signature_integration_required` regardless of caller input or self-asserted local artifacts. Enabling it requires a separately integrated external signature-verification trust root; this work deliberately does not implement a fake signature scheme.
- Risk scanning applies NFKC then retains only ASCII alphanumerics and Han text, eliminating emoji, symbols, zero-width/control characters, punctuation, and spacing before matching. The gate scans the source plus every produced rewrite field and uses the highest resulting risk.
- Rewrite anti-copying rejects normalized title equality unconditionally and combines normalized full-sequence similarity, character/token overlap, source n-gram coverage, longest-common-subsequence (LCS) source coverage, length similarity, and multi-field structural-reuse thresholds. Long titles are rejected at 75% LCS source coverage regardless of padding, or at 60% when candidate and source lengths are at least 90% similar. Seven-to-eleven-character titles use calibrated 75%/65% boundaries. Fixed-interval replacements 3 through 6 across 18/19-character sources and two offsets, insertions 2 through 6, and the corresponding 7/8-character short-title variants are covered, while exact originals are rejected and concretely different short and long angles remain allowed.
- Provides `python -m app.services.benchmark_complete_topic_catalog validate CATALOG`, `seed --output OUTPUT`, and `from-import EXPORT --target-account ACCOUNT [--search-index-video-count N] --output OUTPUT`. Legacy `advertised_total` input is ambiguous and rejects with a migration error rather than being reinterpreted as either v2 count.

## Tests

- `uv run pytest test/services/test_benchmark_complete_topic_catalog.py test/services/test_wx_channel_topic_import.py test/services/test_benchmark_topic_catalog.py -q` — 147 passed.
- `uv run ruff check app/services/benchmark_complete_topic_catalog.py test/services/test_benchmark_complete_topic_catalog.py` — passed.
- `git diff --check` — passed.

## Commit

Initial implementation: `acd3541bf418e6e9961fbc3dd6043d838e7dc8d2`; review remediations are committed separately. Fix round 5 is the commit containing this report.

## Self-review

- Confirmed all 88 observed public titles are seed observations and that no seed is called a complete scrape.
- Confirmed the exchange rejects missing/minimal provenance, reused imported source rows, count mismatches, title normalization mismatch, and unrelated duplicate-audit targets.
- Confirmed the yellow gate remains blocked for caller-filled values and self-asserted local registry/approval artifacts, even where those contain names or recomputable SHA-256 values. There is no code path by which project-controlled approval data can unlock yellow.
- Confirmed punctuation, combining-mark, invisible-character, symbol, and emoji evasions remain red/yellow, and that red/yellow wording in any actual rewrite field takes priority over a green source.
- Confirmed a rewrite cannot be detached from the loaded source catalog, generic one-character structured difference declarations are rejected, and direct or inserted-character copies of the 8-character seed title are rejected while a specific different rewrite remains valid.
- Confirmed long-title fixed replacements at intervals 3, 4, 5, and 6 are rejected for two source lengths and both first-character and nth-character offsets; long-title insertions at intervals 2 through 6 remain rejected. The same matrices cover the 7/8-character short-title branch, while related rewrites with new audiences, observation methods, and wording remain valid at both different and equal lengths.
- Per the task constraint, no network calls, wx_channel execution, certificate/proxy/login action, download, or publishing action was added or invoked.

## Concerns

- `uv run pytest -q` cannot collect ten pre-existing `integrations/health_trend_intelligence/tests` modules because this worktree has not installed or added that integration's `src` package to Python's import path (`ModuleNotFoundError: health_trend_intelligence`). The relevant application/service tests pass.
- The 88-video search count and 79-original-content account label remain separate observation claims, not independent proof. A future independently authenticated export with complete unique-record evidence is required before completeness may be asserted.
- Yellow medical-risk content cannot be produced until an external, independently verifiable signature/trust-root integration is separately authorized and implemented.
