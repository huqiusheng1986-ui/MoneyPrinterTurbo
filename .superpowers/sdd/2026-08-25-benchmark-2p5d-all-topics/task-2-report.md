# Task 2 report — complete topic catalog and risk gate

## Status

Completed. The seed is explicitly incomplete: it contains 15 observed titles, while `advertised_total=77` is retained only with `account_page_claim` evidence.

## Files

- `app/services/benchmark_complete_topic_catalog.py`
- `09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json`
- `test/services/test_benchmark_complete_topic_catalog.py`
- `test/fixtures/wx_channel/duplicate-titles.json`

## Behavior

- Adds the versioned `benchmark-complete-topic-catalog-v1` exchange. It has only public raw titles, deterministic normalized titles, allow-listed sanitized evidence, count/completeness fields, and duplicate-merge audit entries. The schema has no fields for media, transcripts, scripts, cover images, credentials, account assets, or URLs.
- Reuses Task 1's local, read-only `import_wx_channel_topic_export()` projection through `build_catalog_from_topic_import()` and `from-import` CLI. It never launches or contacts wx_channel.
- `collected_count` is validated against the unique retained topics. `is_complete` can only be true when a nonzero exact advertised/collected match consists exclusively of unique `imported_record` topics with local-import evidence. Seed observations can never prove completion.
- Deterministically classifies drug/dose and guaranteed-effect language as red, and rapid loss, fasting, metabolic-consumption, and seasonal "golden period" claims as yellow. The production gate always blocks red; yellow needs a nonblank named reviewer, matching topic ID, and yellow-specific approval; green proceeds.
- Validates original-adjacent rewrite records with source ID, new angle/title, difference rationale, and the seven explicit prohibited similarities: scripts, structure, wording, thumbnails, characters, brand identity, and media.
- Provides `python -m app.services.benchmark_complete_topic_catalog validate CATALOG`, `seed --output OUTPUT`, and `from-import EXPORT --target-account ACCOUNT [--advertised-total N] --output OUTPUT`.

## Tests

- `uv run pytest test/services/test_benchmark_complete_topic_catalog.py test/services/test_wx_channel_topic_import.py test/services/test_benchmark_topic_catalog.py -q` — 85 passed.
- `uv run ruff check app/services/benchmark_complete_topic_catalog.py test/services/test_benchmark_complete_topic_catalog.py` — passed.
- `git diff --check` — passed.

## Commit

Implementation: `acd3541bf418e6e9961fbc3dd6043d838e7dc8d2`.

## Self-review

- Confirmed all 15 exact brief titles are seed observations and that no seed is called a complete scrape.
- Confirmed the exchange rejects missing evidence, count mismatches, unsafe claim evidence, title normalization mismatch, duplicate retained records, and unsupported rewrite similarity lists.
- Confirmed the gate rejects absent, blank-name, and wrong-topic approvals; the risk cases include drug/dose, guaranteed effect, rapid loss, fasting, metabolic consumption, and a safe green control.
- Per the task constraint, no network calls, wx_channel execution, certificate/proxy/login action, download, or publishing action was added or invoked.

## Concerns

- `uv run pytest -q` cannot collect ten pre-existing `integrations/health_trend_intelligence/tests` modules because this worktree has not installed or added that integration's `src` package to Python's import path (`ModuleNotFoundError: health_trend_intelligence`). The relevant application/service tests pass.
- The account-page total remains an observation claim, not independent proof. A future local export with 77 unique, evidenced records is required before completeness may be asserted.
