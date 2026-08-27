# Task 5 final QA

Date: 2026-08-27
Scope: target-account topic catalog and the committed 2.5D sample only.

## Automated evidence

| Requirement | Result | Evidence |
| --- | --- | --- |
| Public-metadata-only WX import, safe fallback and failure isolation | Passed | Import and catalog/rewrite/voice suite: 275 passed, including legacy count API/CLI fail-closed checks. |
| Separate 88 search-index and 79 original-content observations survive catalog exchange and are not overstated as complete | Passed | Catalog v2 stores both counts with separate evidence types/source contexts and remains `is_complete=false`; round-trip and fail-closed catalog tests passed. |
| Red medical topics stay isolated; yellow is fail-closed without externally verifiable approval; production path is green | Passed | Catalog, rewrite, pipeline and sample tests passed. |
| Original rewrite and source-fingerprint checks bind the production path | Passed | Catalog/rewrite suite and 54-case pipeline suite passed. |
| Frozen local take05 authorization remains bound to the sample | Passed | `authorized-voice-manifest-v1.json`, sample review pack and 2.5D tests agree on direct `take05-full`; later auditions are not a replacement. |
| No target-account/source media, music, private WAV, or automatic publishing capability | Passed | Sample QA report marks no music and absent distribution; pipeline, card and 2.5D tests passed. |
| 2.5D asset provenance, text safety, subtitle bounds/Chinese rendering and illustrative charts | Passed | Committed sample QA report has all checks passed; 19 sample tests passed. |
| Output shape and timing | Passed | Committed sample is H.264/yuv420p, 1080×1920, 24 fps, 36.5 s, mono 48 kHz. |
| Idempotence, tamper rejection and atomic failure behavior | Passed | 54-case pipeline suite and card-renderer tests passed. |

## Sample measurements (committed review package)

- Draft SHA-256: `6369a75ba17944ebdbdcd62ee8b7ecb0c0a1bb29af92175a8edeced1355d2cf1`
- Voice manifest SHA-256: `74c4070aa779226ccf09a678fc44d12a3e936e07f80fdc8aa3a9484010023614`
- Catalog public claims: 88 `search_index_video_count` and 79 `account_original_content_count`, each bound to the public UI observation context; `is_complete=false`.
- All bound production text classified green; charts are labelled `示意记录`.
- No publishing interface or enabled publishing flag is present in the reviewed package.

## Result

Automated QA is passed: the current 12-file scope is 389 passed, 0 failed/errors/skipped. The sample remains a draft requiring human review; this is not a release authorization.
