# Task 5 report — end-to-end verification

Date: 2026-08-27

## Implemented / inspected

- Inspected the completed Tasks 1–4 contracts, tests and committed sample review package. No product-code repair was required: the worktree began clean at `8f2a794`.
- Verified public-metadata-only collection, safe WX export fallback, catalog counting/completeness conservatism, medical risk gates, original-adjacent rewrite checks, voice authorization, 2.5D rendering, subtitle bounds, chart labels, media shape, idempotence, tamper handling and absence of automatic publishing.
- Confirmed the later voice auditions are separate evaluation artifacts. The reviewed sample remains bound to frozen authorized direct narration `take05-full`, with no music and no publishing interface.
- Added final QA evidence and a manual follow-up list: `task-5-qa.md` and `task-5-manual-todo.md`.

## Test commands and results

| Command | Result |
| --- | --- |
| `uv run pytest test/services/test_wx_channel_topic_import.py test/services/test_wx_channel_benchmark_import.py test/services/test_benchmark_topic_catalog.py test/services/test_benchmark_complete_topic_catalog.py test/services/test_benchmark_rewrite.py test/services/test_authorized_voice.py -q` | 275 passed in 2.07 s. The result is 275 rather than the review's expected 273 because this round added two legacy API/CLI fail-closed cases. |
| `uv run pytest test/services/test_benchmark_card_renderer.py test/services/test_benchmark_neural_voice_audition.py` | 25 passed in 25.12 s; 10 pre-existing Pydantic deprecation warnings. |
| `uv run pytest test/services/test_benchmark_2p5d_sample.py` | 19 passed in 3.85 s. |
| `uv run pytest test/services/test_run_benchmark_replica_cli.py` | 4 passed in 9.18 s. |
| `uv run pytest test/services/test_benchmark_replica_pipeline.py --junitxml D:\\AI\\cache\\temp\\task5-benchmark-replica-pipeline.xml` | 54 passed, 0 failures, 0 errors, 0 skipped in 193.425 s. The XML was a temporary, uncommitted runner output, not persistent evidence. |
| Relevant 12-file suite (fresh controller run) | 389 passed, 10 warnings in 259.78 s. |
| Relevant Task 1–5 total | 389 passed, 0 failed: the prior 371, plus 4 catalog-schema cases, 12 episode-CLI cases previously omitted from the original relevant set, and 2 legacy count API/CLI fail-closed cases. |
| `uv run pytest` | Not a valid monorepo entry point: collection stopped with 10 `ModuleNotFoundError: health_trend_intelligence` errors because that independent subproject was not started with its own project configuration. No Task 5 test executed in that failed collection. |
| `uv run pytest test -q` | 1 failed, 1,566 passed, 10 skipped, 12 warnings, and 4,374 subtests passed in 531.63 s (1,577 test cases total). The only failure is the unrelated Windows path-separator assertion in `test/services/test_webui_task.py::test_worker_logs_are_available_without_streamlit_session_state`: the actual log path is `./test\\services\\...`, while the test regex expects `./test/services/...`. |

## Changed files

- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/task-5-qa.md`
- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/task-5-manual-todo.md`
- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/task-5-report.md`
- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/task-4-report.md`
- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/progress.md`
- `.superpowers/sdd/2026-08-25-benchmark-2p5d-all-topics/task-2-report.md`
- `app/services/benchmark_complete_topic_catalog.py`
- `test/services/test_benchmark_complete_topic_catalog.py`
- `09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json`
- `09_泛健康日更/work/benchmark-replica-v1/sample-003-2p5d/{topic-rewrite-receipt-v1.json,render/render-receipt-v1.json,qa-report-v1.json,review-pack-v1.json,review-pack-manifest-v1.json}`

## Self-review

- Read the task brief and ledger; checked the worktree and branch diff before changes.
- Reviewed the QA and review-pack bindings: draft digest, 1080×1920 canvas, 36.5-second duration, 24 fps, 48 kHz mono audio, illustrative chart label, green text gate and no-publish contract.
- Confirmed the v2 catalog preserves separate search-index (88) and original-content (79) claims with distinct evidence kinds and source contexts; loading, serialization and the public-observation builder reject missing, conflicting and incorrectly typed claims.
- Confirmed the sample rebind changed only catalog/request-bearing receipts and review metadata. The draft SHA and frozen direct `take05-full` authorization remain unchanged.
- Confirmed documentation does not claim catalogue completeness, medical approval, or publishing authorization.

## Concerns

- The catalog deliberately remains incomplete (`is_complete=false`), despite recording two public UI observations (88 search-index and 79 original-content entries). This is conservative rather than a defect.
- The sample is draft-only and needs the manual steps in `task-5-manual-todo.md`; automated QA cannot establish current consent, medical approval, human readability or platform compliance.
- Root-level `uv run pytest` is unsuitable for the independent `health_trend_intelligence` subproject; it is outside this Task 5 verification scope.
- The current main-project full suite has one unrelated Windows assertion failure in WebUI log formatting: its regex expects `./test/services/...`, while Windows logs `./test\\services\\...`. It was reproduced independently and not changed because it is outside this plan's scope.

## Remediation (review findings)

- Root cause: the v1 catalog exchange model flattened two public UI claims into `advertised_total`, so consumers of the catalog JSON could not distinguish the 88 search-index count from the 79 original-content count. Catalog schema v2 replaces that field with `search_index_video_count` and `account_original_content_count`, each with its own evidence kind and source context. The committed catalog remains `is_complete=false`.
- Test-first repair: four new schema cases failed before the implementation (missing v2 fields and absent dual-count model), then passed after the model, builder, serializer and loader were upgraded. They cover public-observation build → serialize → load round-trip, missing count, conflicting 88/79 ordering, invalid boolean type, and non-collapsing values.
- Downstream review artifacts were rebound to the v2 catalog hash and record both public claims in sample QA. No target-account/source media, draft media, visual asset or frozen voice take was replaced.
- The first remediation added the previously omitted 12-case `test_build_benchmark_episode_cli.py`, taking that run to 387 rather than 371 or a mechanically assumed 383. The current total is recorded below after the additional legacy tests.

## Second remediation (review findings)

- The local-import builder and CLI now require the explicitly named search-index count (`search_index_video_count` / `--search-index-video-count`). A supplied search-index count remains operator-supplied evidence and cannot prove completeness.
- Legacy `advertised_total` input is retained only as a fail-closed migration guard: any non-null API use raises `advertised_total is ambiguous; use search_index_video_count`; the hidden legacy CLI flag exits with `--advertised-total is ambiguous; use --search-index-video-count`. No legacy value is mapped to either v2 count.
- Test-first evidence: the new API and CLI legacy-use tests failed against the prior silent mapping, then passed after the explicit API/CLI change. The six-file import/catalog/rewrite/voice suite reports 275 passed; the complete twelve-file suite reports 389 passed, 0 failed/errors/skipped.

## Third remediation (review finding)

- Expanded the Task 4 Ruff-format command to its three concrete files and verified it with `uv run python -m ruff format --check app/services/benchmark_2p5d_sample.py test/services/test_benchmark_2p5d_sample.py 09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` (3 files already formatted); the only remaining three-dot backticked text in this plan is JSON/comment examples, not commands.

## Final controller verification

- A fresh `uv run pytest test -q` run reports 1 failed, 1,566 passed, 10 skipped, 12 warnings, and 4,374 subtests passed in 531.63 s. The current total is therefore 1,577; the prior 1,571 figure predates the six catalog schema/legacy-guard tests and is historical only.
- The relevant 12-file suite is freshly green at 389 passed with 10 warnings in 259.78 s, and Ruff lint is freshly passed.
- A broad Ruff format check would propose reformatting nine files. No batch formatting was performed, and format check is not recorded as passed because CI runs `ruff check`, not format enforcement.
