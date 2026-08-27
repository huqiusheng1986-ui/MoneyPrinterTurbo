# Task 4 report — 2.5D/3D data-interaction real-voice sample

## Status

Completed after two remediation rounds. The scoped re-review confirmed that the clinical footer and ghosting findings were addressed, then identified that the clean single global transform no longer met the layered image-base parallax requirement. The second remediation restores three different image-depth motions with a single-source continuous mesh, without reintroducing overlapping source copies. The actual adjacent rewrite remains `green`, the local source and visual hashes match exactly, and the pipeline rendered and committed a real review-only MP4 plus the complete review package. This second remediation has not yet received another independent verdict; the encoded-frame, mesh-structure, and contract checks below are implementation-side evidence for re-review.

## Implementation commits

- `07e513e` — `feat: render hash-bound 2.5D wellness sample`
- `76e4374` — `fix: remediate 2.5D sample review findings`
- `24b58dd` — `fix: restore artifact-free depth parallax`

## Delivered

- `app/services/benchmark_2p5d_sample.py` implements the Task 2 rewrite/gate binding, source and asset hash gates, shifted subtitle contract, illustrative chart/storyboard contract, two-pass local loudness normalization, a single-source continuous semantic depth-mesh renderer with independent programmatic z motion, FFmpeg/ffprobe verification, atomic package publication, strict absence of publish/upload fields, and render-contract-bound idempotence.
- `09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` exposes only catalog, voice, visual asset, and output arguments. It has no publishing, upload, network, cloning, or voice-substitution option.
- `09_泛健康日更/benchmark/assets/sample-003-2p5d/meal-observation-2p5d-bg-v1.png` is committed at the task-supplied SHA-256.
- `09_泛健康日更/work/benchmark-replica-v1/sample-003-2p5d/` contains the topic/rewrite receipt, green risk-gate receipt, direct-voice provenance, shifted transcript and SRT, visual manifest, storyboard, evidence receipt, contact sheet, an encoded-frame QA sheet, actual MP4, render receipt, QA report, review pack, and artifact hash manifest.
- No source WAV or normalized intermediate WAV is committed or retained in the review package. No music is used; the package says so explicitly.

## Gate and source bindings

- Source topic: `topic-seed-06`, `决定减肥前最应该做的是什么？`.
- Rewritten title: `饭后犯困，先别只怪这一顿：连续观察3个变量`.
- Task 2 gate: `green`, `production_allowed=true`, `green_no_medical_approval_required`.
- Direct source voice SHA-256: `81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1`.
- Visual asset SHA-256: `8356780d390ce466d7a8a1ab6aedc7fe9c8c178b4d9ccca97de67fab2f8e03a1`.
- Request SHA-256: `d579a6db6c7d39934b9e5cd9fe12696ef636e5fc1bfb57adad826f373bbe7eeb`.
- Voice use is direct local narration, not cloned, uploaded, networked, or substituted. The source is checked before and after normalization; the visual is checked before rendering, after rendering, and after contact-sheet generation.

## Render and QA evidence

- Draft: `09_泛健康日更/work/benchmark-replica-v1/sample-003-2p5d/render/draft.mp4`.
- SHA-256: `6369a75ba17944ebdbdcd62ee8b7ecb0c0a1bb29af92175a8edeced1355d2cf1`.
- Probe: 1080×1920, 24 fps, 876 frames, 36.500 seconds, H.264/yuv420p, AAC 48 kHz mono, 4,696,034 bytes. A full decode completed without errors.
- Final encoded audio measurement: `-19.15 LUFS`, `-1.94 dBTP`; normalization target is `-19 LUFS / -2 dBTP`. No pitch or speed change is used.
- Subtitles are shifted by the actual 4.7-second trim. First cue is `00:00:00,470 --> 00:00:02,890`; final cue ends at `00:00:36,270`, within the 36.5-second video.
- All three charts are programmatic and visibly labeled `示意记录`; the three-day tracks are `睡眠 / 吃饭 / 活动`. The conclusion burns the explicit two-line footer `若白天困倦持续、原因不明或影响生活，` / `请咨询医生或医疗专业人员。`; the render-time width guard and regression test confirm both lines fit the footer panel.
- The visual source still appears exactly once per frame, but it is no longer flattened to one global transform. A 9×16 continuous semantic depth mesh assigns different motion to background, subject/table, and foreground-prop regions. Its 144 destination cells cover every one of the 540×960 working pixels exactly once, and neighboring cells reuse identical source boundary nodes; therefore no output pixel blends overlapping source-image layers and no mesh gap is available to form a seam. Safe overscan supplies all source samples.
- At 20.0 seconds the named image tracks are materially distinct and nonzero: background `dx=-0.7401, dy=-0.1776, scale=1.01919`; subject/table `dx=-2.3848, dy=-0.5721, scale=1.02055`; foreground props `dx=-3.7827, dy=-0.9075, scale=1.02171`. The programmatic panel has separate `z_speed=1.22` and its own oscillation rather than inheriting any of the three image-depth speeds.
- `preview/critical-frame-qa.png` was decoded from the final MP4 at exactly 20.0, 34.2, and 36.2 seconds. Manual inspection of that sheet and separate full-resolution extractions at all three timestamps found one clean head silhouette and table edge, no ghosting or mesh seams, and a readable footer with no overflow. Comparing the two conclusion frames shows the intended light differential motion among background, subject/table, foreground props, and the programmatic panel. The sheet is 1080×640, 621,268 bytes, SHA-256 `b9e0e6a9ccd3dbcb72e1ce8c1d88a21dd4af8290d957e5d9f5f8932779ca130a`, and is included in the artifact manifest.
- A production CLI call after the second remediation returned `already_complete`; draft SHA-256 and modification time were unchanged. This round performed one formal render in 160.98 seconds and did not repeat it.
- Package scan found zero publish/upload fields or CLI flags and zero retained WAV files.

## Verification

- TDD RED was observed for the missing service, missing media functions, missing CLI bootstrap, and the stricter no-publish-field contract before each implementation step.
- Remediation TDD RED was separately observed for the generic safety footer, missing fitted footer lines, three source-pixel layers, missing final-MP4 frame QA, and a request fingerprint that did not yet bind the render contract. The added regressions cover all five cases.
- Second-remediation TDD RED was observed for the absent continuous depth mesh and absent distinct depth/z tracks. The new structural tests inspect the real mesh cells, prove per-pixel destination coverage is exactly one, prove shared source nodes are continuous, and require three different nonzero image transforms plus a fourth programmatic-panel z speed.
- `python -m pytest test/services/test_benchmark_2p5d_sample.py test/services/test_benchmark_complete_topic_catalog.py test/services/test_benchmark_topic_catalog.py test/services/test_authorized_voice.py -q` — 144 passed.
- `python -m ruff check app/services/benchmark_2p5d_sample.py test/services/test_benchmark_2p5d_sample.py 09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` — passed.
- `python -m ruff format --check app/services/benchmark_2p5d_sample.py test/services/test_benchmark_2p5d_sample.py 09_泛健康日更/scripts/render_benchmark_2p5d_sample.py` — all 3 files already formatted.
- `python -m app.services.benchmark_complete_topic_catalog validate 09_泛健康日更/benchmark/心上解忧铺减脂观/public-topic-catalog-v2.json` — passed.
- `git diff --cached --check` — passed before the implementation commit.

## Self-review and concerns

- The source catalog remains explicitly incomplete despite containing all 88 unique public titles observed on 2026-08-26: the search index displayed 88 videos while the account page separately displayed 79 original contents, and UI text/screenshot hashes do not authenticate remote completeness. That does not detach this sample—the exact title-bound `topic-seed-06` record exists and the bound rewrite passes the production gate—but it is not proof of a complete account archive.
- The NHS and CDC links were supplied by the task brief and retained in the evidence receipt. They were not refetched because the task prohibited network use; the package does not claim a fresh retrieval.
- The visual manifest records `2026-08-26` as the project asset delivery date. A provider-side generation timestamp was not available offline, and the manifest states that basis instead of presenting it as provider metadata.
- Obsolete derived packages from the earlier rebuilds, the pre-depth-mesh snapshot, and temporary visual-QA frames were moved to the Windows Recycle Bin rather than permanently erased. They are outside the workspace and recoverable until the Recycle Bin is emptied; they contain obsolete copies or decoded frames of the same approved voice-in-video output, not the source WAV.
