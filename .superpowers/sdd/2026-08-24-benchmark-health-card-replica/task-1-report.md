# Task 1 — Benchmark topic catalog report

## Scope and data boundary

- Added an immutable, fail-closed `benchmark-topic-catalog-v1` loader and deterministic safe-topic ranking service.
- The catalog stores only public title, displayed duration, generic numeric `public_metric`, abstract topic, source label, and offset-aware observation timestamp.
- It has no media URL field, media content, account identifier, script, illustration, audio, music, or benchmark visual asset.
- `public_metric` is deliberately generic. It is not interpreted as plays, likes, or any other verified platform metric.

## Observed seed records

The seed preserves the three authoritative observations supplied for this task, all with source label `微信视频号公开账号页面` and timestamp `2026-08-24T17:16:55+08:00`:

1. `体重突然涨了1-2斤，就是长胖了吗？90%的人都不知道长1斤纯脂肪究竟需要多大的热量缺口！` — `01:15`, `92`, `短期体重上涨不等于脂肪增加`.
2. `减肥减到多少算成功？看这4个指标就够了，这4个指标的变化，才是你真正的健康减肥成功！` — `00:56`, `326`, `减重成效应综合观察体重以外指标`.
3. `减肥的黄金40天要来了！为什么三伏天是减脂的黄金期？` — `00:39`, `5313`, `季节性减脂效果暗示`.

The third record is retained as public metadata for auditability but receives the derived `medical_red_risk` flag and is excluded from ranking because its seasonal “黄金减脂期” framing implies an unsupported efficacy claim.

## TDD evidence

- RED: Added schema, timestamp, normalized-title deduplication, numeric ranking, URL rejection, and red-risk tests. The first direct import failed with `ModuleNotFoundError: app.services.benchmark_topic_catalog` before implementation. The initial `pytest` executable was absent; installing only pytest then allowed the suite to run.
- RED: Added the observed-seed test; it failed as expected with `[5313, 326, 92]` because the first red-risk matcher missed `减脂的黄金期`.
- GREEN: Extended the matcher and ran the focused suite successfully: `6 passed in 0.07s`.
- Regression: `test/services/test_benchmark_topic_catalog.py` plus `test/services/test_health_content.py` passed: `212 passed in 0.72s`.
- Syntax: `py_compile app/services/benchmark_topic_catalog.py` completed successfully.

## Self-review

- Verified frozen dataclasses, exact-key schemas, offset-aware timestamps, whitespace/Unicode-normalized deduplication, numeric—not lexicographic—metric ordering, and deterministic title tie-breaking.
- The template intentionally uses placeholders and is not an observed-record dataset.
- Risk classification is conservative but lexical: it prevents automatic selection, not medical fact verification. Downstream medical evidence review remains required.

## Follow-up: media-location boundary repair

- Review found that the original HTTP-focused matcher could admit protocol-relative locations, non-HTTP URI schemes, and data URIs in text fields.
- RED: Added a parameterized real-loader test spanning all five catalog text fields and `//cdn.example.test/benchmark.mp4`, `s3://bucket/benchmark.mp4`, `ipfs://cid/benchmark.mp4`, and `data:video/mp4;base64,AA==`. Before the repair, it produced `20 failed, 7 passed`; failures showed both silent acceptance and later duration/timestamp validation instead of the media-location rejection. A further RED case for bare `www.example.test/benchmark.mp4` produced the expected five failures after the initial repair exposed that regression.
- GREEN: Replaced the narrow matcher with a structural validator that rejects protocol-relative locations, any `scheme://` location, bare `www.` locations, and comma-formed data URIs. It does not treat ordinary Chinese text with either a full-width or ASCII colon as a URI; both are covered by real-loader tests.
- Verification: focused catalog and `health_content` regression tests passed: `239 passed in 1.26s`.

## Follow-up: media-location boundary repair round 2

- Review found two undocumented bypass caps in the structural matcher: a 32-character scheme limit and a 128-character data-URI header limit.
- RED: Added real-loader boundary cases for `abcdefghijklmnopqrstuvwxyzabcdefg://bucket/benchmark.mp4` and a `data:video/` header with 129 `x` characters before its comma. The focused run failed as expected: `2 failed, 33 passed`, because both values bypassed the capped matcher.
- GREEN: Removed both arbitrary caps. The policy now rejects an unbounded ASCII URI authority scheme and an unbounded non-whitespace data header through its structural delimiter, while ordinary Chinese text with full-width and ASCII colons remains covered by the prior acceptance tests.
- Verification: focused catalog and `health_content` regression tests passed: `241 passed in 1.14s`; `py_compile` also passed.
