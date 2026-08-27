# SDD ledger — plan: docs/superpowers/plans/2026-08-25-benchmark-2p5d-all-topics.md

## Pre-flight interface scan

| Tasks | Producer → consumer/interface | Finding |
|---|---|---|
| 1 → 2 | wx_channel normalized records → topic catalog | Clean; Task 2 must preserve source and incomplete-count fields. |
| 2 → 4 | risk-gated original topic → sample builder | Clean; red is forbidden and yellow remains fail-closed until externally verifiable approval exists. |
| 3 → 4 | authorized voice manifest → narration renderer | Clean; missing engine must fail visibly or use an explicitly authorized fallback. |
| 4 → 5 | rendered assets/review package → QA | Clean; no publishing interface is permitted. |
| 1 | import-only code vs wx_channel system interception | Clean; adapter deliberately excludes certificates, proxy control, downloading and decryption. |
| 2 | full catalog goal vs currently observed subset | Ruling: retain the separate 88-video search claim and 79-original-content label, but never claim authenticated completeness from UI hashes alone — avoids fabricated completeness; if wrong, the catalog may understate completeness but cannot overclaim it. |
| 3 | “use my voice” vs existing candidate files | Ruling: require an explicit asset manifest pointing to a locally verified user-authorized sample — protects against selecting a similarly named synthetic audition; if wrong, manual manifest setup is extra work. |
| 4 | 3D/2.5D request vs MiniMax H3 | Ruling: treat H3 as a voice capability unless local implementation proves visual generation; use image generation/programmatic layers for visuals — avoids assigning a speech model the wrong job; if wrong, an optional visual provider is left unused. |
| 5 | end-to-end verification | Clean; automatic publish remains absent and is asserted in tests. |

Task 1: fix round 1/5 (4 addressed, 1 open — generic nested JSON discovery; commits 4216673..4ff642b)
Task 1: fix round 2/5 (1 addressed, 1 open — nested comment/detail false positives; commit 583fd85)
Task 1: fix round 3/5 (0 addressed, 1 open — wrapper privilege bypass; commit f680b22)
Task 1: fix round 4/5 (0 addressed, 1 open — direct generic-wrapper comment entries; commit 62d6f5f)
Task 1: fix round 5/5 (1 addressed, 0 open; commit b9cdd47)
Task 1: complete (commits 1cda62a..b9cdd47, review clean)

Task 2: fix round 1/5 (2 addressed, 3 open — trusted approval, risk normalization, rewrite gate; commit 3d52a2d)
Task 2: fix round 2/5 (2 addressed, 2 open — authenticated yellow approval and short-copy bypass; commit d9cf0d3)
Task 2: fix round 3/5 (2 addressed, 1 open — dense replacement bypass; commit 9f33122)
Task 2: fix round 4/5 (1 addressed, 1 open — 79–84% replacement copy; commit 6842420)
Task 2: fix round 5/5 (2 addressed, 0 open; commit 5460f72)
Task 2: Ruling: yellow production remains fail-closed until an externally verifiable signature trust root is integrated — ordinary hashes and reviewer-name fields do not authenticate approval — if wrong, safe yellow topics require an extra external approval step.
Task 2: complete (commits b9cdd47..5460f72, review clean)

Task 3: fix round 1/5 (1 addressed, 0 open — frozen manifest/job binding; commit 9a7ac86)
Task 3: Ruling: take04 remains disabled because its verified SHA-256 is absent from the approved manifest — prevents an unverified backup recording from entering production — if wrong, a valid backup is unavailable until its hash is registered.
Task 3: complete (commits 5460f72..9a7ac86, review clean)

Task 4: fix round 1/5 (footer wording and transition ghosting addressed; commits 76e4374..637b296; one open issue — flattened depth treatment)
Task 4: fix round 2/5 (single-source semantic depth mesh and multi-speed parallax addressed; commits 24b58dd..99d2eb8)
Task 4: complete (commits 07e513e..99d2eb8, review clean; 1080×1920, 36.5 s, direct authorized take05 voice, no music, no publish)

Task 2 addendum: public UI re-observation on 2026-08-26 found two distinct current claims: 88 search-index videos and 79 original contents. The earlier 77 count was stale. Scrolling reached the bottom and yielded 88 unique public titles; screenshots/text are represented only by hashes and no target media was saved.
Task 2 addendum ruling: retain `is_complete=false` despite the 88/88 visible count because local hashes do not authenticate the remote UI. This avoids overstating cryptographic completeness; if wrong, the catalog is conservatively marked incomplete while still containing every currently visible title.

Final branch review remediation: all four important findings and both minor findings addressed. The committed sample package is rebound to the current 88-title catalog; every rendered text surface is included in the green medical gate and request hash; the exact full take is authorized by the frozen voice manifest; topic IDs are stable by normalized title; topic-import symlink components are rejected before resolution; and stale 15/77 reports now record the separate 88/79 observations. Related suite: 359 passed. Full repository: 2052 passed, 10 skipped, 5 unrelated failures (four health-trend boundary-audit failures and one Windows path-separator log assertion).

2026-08-27 resume: Task 5 is the first task without a completion line. The bundled Bash helper was unavailable because this Windows host routed `bash` to an unconfigured WSL instance; the controller created the equivalent plan-scoped ignored brief directly. Product code was unchanged.

Task 5: complete — remediation upgraded the catalog exchange to v2 so catalog-only consumers retain the distinct 88 search-index and 79 original-content claims with evidence contexts; it remains `is_complete=false`. The related suite is 389 passed, 0 failed (prior 371 + 4 new schema tests + 12 previously omitted episode-CLI tests + 2 legacy count API/CLI fail-closed tests). The local-import API/CLI now accept only explicit search-index count names; any legacy advertised-total input rejects as ambiguous rather than being relabelled. The committed sample receipts/review pack were rebound to the v2 catalog only; draft media and frozen take05 authorization were unchanged. Fresh controller `uv run pytest test -q`: 1 failed, 1,566 passed, 10 skipped, 12 warnings, and 4,374 subtests passed in 531.63 s (1,577 total); the only failure remains the out-of-scope Windows path-separator assertion in `test_webui_task.py`, whose regex expects `./test/services/...` while the log is `./test\\services\\...`. The old 1,571 count predates six added catalog schema/legacy-guard tests. Final QA, manual follow-up, and report are in the plan-scoped SDD directory.
