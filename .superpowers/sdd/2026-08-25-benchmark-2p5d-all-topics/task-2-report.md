# Task 2 report — complete topic catalog and risk gate

## Status

Completed after independent-review remediation. The seed is explicitly incomplete: it contains 15 observed titles, while `advertised_total=77` is retained only with `account_page_claim` evidence.

## Files

- `app/services/benchmark_complete_topic_catalog.py`
- `09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json`
- `test/services/test_benchmark_complete_topic_catalog.py`
- `test/fixtures/wx_channel/duplicate-titles.json`

## Behavior

- Adds the versioned `benchmark-complete-topic-catalog-v1` exchange. It has only public raw titles, deterministic normalized titles, allow-listed sanitized evidence, count/completeness fields, and duplicate-merge audit entries. The schema has no fields for media, transcripts, scripts, cover images, credentials, account assets, or URLs.
- Reuses Task 1's local, read-only `import_wx_channel_topic_export()` projection through `build_catalog_from_topic_import()` and `from-import` CLI. It never launches or contacts wx_channel.
- `collected_count` is validated against the unique retained topics. `is_complete` additionally requires a nonzero exact advertised/collected match, every topic to be an `imported_record`, complete local-import provenance (`source_file`, SHA-256, export format, and nonempty positive source rows), and no source row reused across claimed topics. Seed observations and minimal evidence can never prove completion.
- Deterministically classifies drug/dose and guaranteed-effect language as red, and rapid loss, fasting, metabolic-consumption, and seasonal "golden period" claims as yellow after NFKC, whitespace, punctuation, combining-mark, and invisible-character normalization. The production gate always blocks red. Yellow requires an explicit affirmative, source-topic-bound medical approval with real reviewer name, internal ID, role, approval ID, offset-aware timestamp, and a SHA-256 of the exact source topic plus validated rewrite.
- Duplicate audits must point to an existing target with the same normalized title and carry independently verifiable local-import row provenance.
- Validates original-adjacent rewrite records against the loaded catalog. Each needs an existing source ID, a non-copy title, substantive rewrite angle/rationale, structured audience/problem, outline, and treatment differences, and the seven explicit prohibited similarities: scripts, structure, wording, thumbnails, characters, brand identity, and media. The production gate requires this bound rewrite record.
- Provides `python -m app.services.benchmark_complete_topic_catalog validate CATALOG`, `seed --output OUTPUT`, and `from-import EXPORT --target-account ACCOUNT [--advertised-total N] --output OUTPUT`.

## Tests

- `uv run pytest test/services/test_benchmark_complete_topic_catalog.py test/services/test_wx_channel_topic_import.py test/services/test_benchmark_topic_catalog.py -q` — 98 passed.
- `uv run ruff check app/services/benchmark_complete_topic_catalog.py test/services/test_benchmark_complete_topic_catalog.py` — passed.
- `git diff --check` — passed.

## Commit

Initial implementation: `acd3541bf418e6e9961fbc3dd6043d838e7dc8d2`; review remediation is committed separately.

## Self-review

- Confirmed all 15 exact brief titles are seed observations and that no seed is called a complete scrape.
- Confirmed the exchange rejects missing/minimal provenance, reused imported source rows, count mismatches, title normalization mismatch, and unrelated duplicate-audit targets.
- Confirmed the gate rejects absent, one-character, wrong-topic, wrong-hash, or malformed approvals; punctuation, combining-mark, and invisible-character evasions remain red/yellow.
- Confirmed a rewrite cannot be detached from the loaded source catalog and generic one-character structured difference declarations are rejected.
- Per the task constraint, no network calls, wx_channel execution, certificate/proxy/login action, download, or publishing action was added or invoked.

## Concerns

- `uv run pytest -q` cannot collect ten pre-existing `integrations/health_trend_intelligence/tests` modules because this worktree has not installed or added that integration's `src` package to Python's import path (`ModuleNotFoundError: health_trend_intelligence`). The relevant application/service tests pass.
- The account-page total remains an observation claim, not independent proof. A future local export with 77 unique, evidenced records is required before completeness may be asserted.
