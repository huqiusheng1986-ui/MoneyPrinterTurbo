# Daily Health Orchestration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the approved health-trend, five-draft and review-package pipeline daily at 07:30 Asia/Shanghai without automatic publishing.

**Architecture:** Add one resumable orchestrator that calls the three earlier phase CLIs through explicit filesystem contracts. Each run owns a dated directory, a lock, per-slot status and an immutable final review manifest; scheduling is added only after a manual end-to-end run succeeds.

**Tech Stack:** Python 3.11+, subprocess/json/pathlib, pytest, Codex recurring automation or Windows Task Scheduler

**Spec:** `docs/superpowers/specs/2026-08-24-daily-health-trend-card-video-system-design.md`

## Global Constraints

- Start time is 07:30 Asia/Shanghai; target review package time is 08:30.
- A failed platform or video slot must not block unaffected work.
- The output is five drafts and an audit package, never a published post.
- Red-risk medical topics stop before production.
- Existing user worktree changes must be preserved.
- Scheduling is enabled only after one dry run and one real manual run pass.

---

### Task 1: Implement the resumable daily run state

**Files:**
- Create: `app/services/health_daily_run.py`
- Create: `test/services/test_health_daily_run.py`

**Interfaces:**
- Consumes: `DailyRunConfig(date, timezone, crawler_exports, output_root, music_catalog)`
- Produces: `DailyRunState(run_id, stages, slots, started_at, updated_at, automatic_publishing=False)`

- [ ] **Step 1: Write state transition tests**

```python
state = new_run(CONFIG)
state = mark_stage(state, "trend_selection", "succeeded", receipt="ranking.json")
state = mark_slot(state, 3, "render", "failed", error_code="card_manifest_invalid")
assert state.slots[2].status == "failed"
assert state.automatic_publishing is False
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_health_daily_run.py -q`

Expected: FAIL because the module does not exist.

- [ ] **Step 3: Implement atomic state writes and a lock file**

Use exclusive creation for `<run>/run.lock`, write state to a sibling temporary file, `fsync`, then `os.replace`. A stale lock may be reported but never automatically deleted.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_daily_run.py -q`

Expected: PASS.

```bash
git add app/services/health_daily_run.py test/services/test_health_daily_run.py
git commit -m "feat: track resumable daily health runs"
```

### Task 2: Add the end-to-end daily pipeline CLI

**Files:**
- Create: `09_泛健康日更/scripts/run_daily_health_pipeline.py`
- Create: `test/services/test_daily_health_pipeline_cli.py`

**Interfaces:**
- Consumes: `--date`, `--crawler-export-root`, `--output-root`, `--music-catalog`, `--dry-run`
- Produces: dated run directory, five slot directories, `daily-review-package-v1.json`, `daily-review-v1.md`

- [ ] **Step 1: Write a subprocess-isolated dry-run test**

```python
result = run_pipeline("--date", "2026-08-24", "--crawler-export-root", exports, "--output-root", output, "--music-catalog", catalog, "--dry-run")
assert result.returncode == 0
review = json.loads((output / "2026-08-24" / "daily-review-package-v1.json").read_text("utf-8"))
assert len(review["slots"]) == 5
assert review["automatic_publishing"] is False
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_daily_health_pipeline_cli.py -q`

Expected: FAIL because the CLI does not exist.

- [ ] **Step 3: Implement explicit stage calls**

Call, in order, `build_daily_trend_selection.py`, existing health batch validation, script/card manifest generation, `build_card_episode.py`, mechanical QA and review packaging. Capture argv, exit code, timestamps and receipt paths; never capture or serialize secrets.

- [ ] **Step 4: Add partial-failure test**

Make slot 3's renderer return exit code 3. Assert slots 1, 2, 4 and 5 complete, the overall result is `review_required`, and no publish command is present.

- [ ] **Step 5: Run tests and commit**

Run: `pytest test/services/test_daily_health_pipeline_cli.py test/services/test_health_daily_run.py -q`

Expected: PASS.

```bash
git add 09_泛健康日更/scripts/run_daily_health_pipeline.py test/services/test_daily_health_pipeline_cli.py
git commit -m "feat: orchestrate five daily health drafts"
```

### Task 3: Verify manually before enabling the schedule

**Files:**
- Modify: `09_泛健康日更/data/trend-intelligence/README.md`
- Create: `09_泛健康日更/templates/daily-health-run-config.example.json`

**Interfaces:**
- Consumes: real local MediaCrawler export paths and a validated local music catalog
- Produces: one manual review package accepted by the user before scheduler creation

- [ ] **Step 1: Run a no-generation dry run**

Run: `python 09_泛健康日更/scripts/run_daily_health_pipeline.py --date 2026-08-24 --crawler-export-root ../MediaCrawler/data --output-root 09_泛健康日更/data/daily-runs --music-catalog resource/songs/catalog.json --dry-run`

Expected: five safe candidates, no media downloads, no API generation calls and `automatic_publishing=false`.

- [ ] **Step 2: Run one real five-draft batch manually**

Run the same command without `--dry-run` only after visual assets, voice configuration and catalog audit pass.

Expected: five independent slot results plus one review package; any yellow medical item is clearly marked for human review.

- [ ] **Step 3: Record the operator procedure**

Document exact start, resume, inspect and failure-recovery commands in the trend-intelligence README. State explicitly that stale locks require human inspection.

- [ ] **Step 4: Run the full focused regression suite**

Run: `pytest test/services/test_health_trend_ranker.py test/services/test_daily_trend_selection_cli.py test/services/test_health_card_manifest.py test/services/test_health_card_renderer.py test/services/test_build_card_episode_cli.py test/services/test_health_music.py test/services/test_daily_health_pipeline_cli.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add 09_泛健康日更/data/trend-intelligence/README.md 09_泛健康日更/templates/daily-health-run-config.example.json
git commit -m "docs: add daily health pipeline operations"
```

### Task 4: Create the recurring 07:30 automation

**Files:**
- No repository code changes; use the product automation facility after Task 3 passes.

**Interfaces:**
- Consumes: verified runner command and Asia/Shanghai timezone
- Produces: one daily trigger at 07:30 with task output linked to the review package

- [ ] **Step 1: Confirm the manual-run receipt is successful**

Read `daily-review-package-v1.json` and require `automatic_publishing=false`, five slot entries and no unsafe red-risk slot.

- [ ] **Step 2: Create the recurring automation**

Configure a daily 07:30 Asia/Shanghai trigger whose instruction runs the verified pipeline and reports the review-package path. It must not publish, upload or send content.

- [ ] **Step 3: Trigger one test run and inspect the result**

Expected: a new dated run or an idempotent already-complete result, never duplicate drafts for the same run ID.

- [ ] **Step 4: Record automation identity in the operator documentation**

Store only the automation name/ID and schedule; do not store credentials or session data.

