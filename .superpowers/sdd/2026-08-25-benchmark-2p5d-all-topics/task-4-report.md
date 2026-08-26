# Task 4 report — 2.5D/3D data-interaction real-voice sample

## Status

Completed. The actual adjacent rewrite classified `green`, the local source and visual hashes matched exactly, and the pipeline rendered and committed a real review-only MP4 plus the complete review package.

## Implementation commit

- `07e513e` — `feat: render hash-bound 2.5D wellness sample`

## Delivered

- `app/services/benchmark_2p5d_sample.py` implements the Task 2 rewrite/gate binding, source and asset hash gates, shifted subtitle contract, illustrative chart/storyboard contract, two-pass local loudness normalization, deterministic three-layer parallax renderer, FFmpeg/ffprobe verification, atomic package publication, strict absence of publish/upload fields, and hash-bound idempotence.
- `09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` exposes only catalog, voice, visual asset, and output arguments. It has no publishing, upload, network, cloning, or voice-substitution option.
- `09_泛健康日更/benchmark/assets/sample-003-2p5d/meal-observation-2p5d-bg-v1.png` is committed at the task-supplied SHA-256.
- `09_泛健康日更/work/benchmark-replica-v1/sample-003-2p5d/` contains the topic/rewrite receipt, green risk-gate receipt, direct-voice provenance, shifted transcript and SRT, visual manifest, storyboard, evidence receipt, contact sheet, actual MP4, render receipt, QA report, review pack, and artifact hash manifest.
- No source WAV or normalized intermediate WAV is committed or retained in the review package. No music is used; the package says so explicitly.

## Gate and source bindings

- Source topic: `topic-seed-06`, `决定减肥前最应该做的是什么？`.
- Rewritten title: `饭后犯困，先别只怪这一顿：连续观察3个变量`.
- Task 2 gate: `green`, `production_allowed=true`, `green_no_medical_approval_required`.
- Direct source voice SHA-256: `81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1`.
- Visual asset SHA-256: `8356780d390ce466d7a8a1ab6aedc7fe9c8c178b4d9ccca97de67fab2f8e03a1`.
- Request SHA-256: `c38a0ce6fa79637c30cad871977ec2dc3b212f9dff8bf309c4702ddc67762ea8`.
- Voice use is direct local narration, not cloned, uploaded, networked, or substituted. The source is checked before and after normalization; the visual is checked before rendering, after rendering, and after contact-sheet generation.

## Render and QA evidence

- Draft: `09_泛健康日更/work/benchmark-replica-v1/sample-003-2p5d/render/draft.mp4`.
- SHA-256: `9808f571538c3137fd238cf37cc3179db749bf2a2b41284712ee18306e035084`.
- Probe: 1080×1920, 24 fps, 36.500 seconds, H.264/yuv420p, AAC 48 kHz mono, 4,151,789 bytes.
- Final encoded audio measurement: `-19.15 LUFS`, `-1.94 dBTP`; normalization target is `-19 LUFS / -2 dBTP`. No pitch or speed change is used.
- Subtitles are shifted by the actual 4.7-second trim. First cue is `00:00:00,470 --> 00:00:02,890`; final cue ends at `00:00:36,270`, within the 36.5-second video.
- All three charts are programmatic and visibly labeled `示意记录`; the three-day tracks are `睡眠 / 吃饭 / 活动`. The conclusion burns the persistent/unexplained daytime-sleepiness professional-advice footer.
- Visual review covered the committed contact sheet and actual MP4 keyframes at 0.7, 14.6, 27.4, and 34.2 seconds. Typography, subtitles, chart labels, and footer remained inside the safe region. Frame MD5 inspection found 875 unique frames among 876 encoded frames.
- A second production CLI call returned `already_complete`; draft SHA-256 and modification time were unchanged. Two independent full renders also produced the same draft SHA-256.
- Package scan found zero publish/upload fields or CLI flags and zero retained WAV files.

## Verification

- TDD RED was observed for the missing service, missing media functions, missing CLI bootstrap, and the stricter no-publish-field contract before each implementation step.
- `python -m pytest test/services/test_benchmark_2p5d_sample.py test/services/test_benchmark_complete_topic_catalog.py test/services/test_benchmark_topic_catalog.py test/services/test_authorized_voice.py -q` — 138 passed.
- `python -m ruff check app/services/benchmark_2p5d_sample.py test/services/test_benchmark_2p5d_sample.py 09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` — passed.
- `python -m ruff format --check ...` — all 3 files already formatted.
- `python -m app.services.benchmark_complete_topic_catalog validate 09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json` — passed.
- `git diff --cached --check` — passed before the implementation commit.

## Self-review and concerns

- The source catalog remains an explicitly incomplete seed: 15 collected public-title observations versus an account-page claim of 77. That does not detach this sample—the exact `topic-seed-06` record exists and the bound rewrite passes the production gate—but it is not evidence of a complete account catalog.
- The NHS and CDC links were supplied by the task brief and retained in the evidence receipt. They were not refetched because the task prohibited network use; the package does not claim a fresh retrieval.
- The visual manifest records `2026-08-26` as the project asset delivery date. A provider-side generation timestamp was not available offline, and the manifest states that basis instead of presenting it as provider metadata.
- During the stricter package rebuild, the obsolete first derived package was moved to the Windows Recycle Bin rather than permanently erased after direct recursive deletion was blocked. It is outside the workspace and recoverable until the Recycle Bin is emptied; it contains an obsolete copy of the same approved voice-in-video output, not the source WAV.
