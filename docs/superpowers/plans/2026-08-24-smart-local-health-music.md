# Smart Local Health Music Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Select rights-tracked local background music by health-topic mood and risk while preserving a voice-only fallback.

**Architecture:** Keep the existing safe BGM storage and mixing behavior. Add a catalog beside the library, validate every referenced audio file through the existing BGM resolver, and perform deterministic selection before video assembly rather than changing the global random selector.

**Tech Stack:** Python 3.11+, JSON, existing FFmpeg validation, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-daily-health-trend-card-video-system-design.md`

## Global Constraints

- Initial catalog target is 8–12 rights-cleared instrumental tracks.
- Required moods are `calm`, `warm`, `light`, `science`, and `warning`.
- Music is normally mixed at 0.08–0.15 relative volume with fade-in/out.
- Warning topics cannot receive overly upbeat or sensational tracks.
- Five videos from one daily batch should avoid repeats when alternatives exist.
- No confident match means a voice-only output, not random music.

---

### Task 1: Add the validated local music catalog

**Files:**
- Create: `app/services/health_music.py`
- Create: `test/services/test_health_music.py`
- Create: `resource/songs/catalog.example.json`

**Interfaces:**
- Consumes: `load_catalog(path: Path) -> MusicCatalog`
- Produces: `MusicTrack(id, file_name, moods, risk_levels, bpm_band, rights_note, sha256)`

- [ ] **Step 1: Write fail-closed catalog tests**

```python
def test_catalog_rejects_missing_rights_note(tmp_path):
    with pytest.raises(MusicCatalogError, match="rights_note"):
        load_catalog(write_catalog(tmp_path, rights_note=""))

def test_catalog_rejects_hash_mismatch(tmp_path):
    with pytest.raises(MusicCatalogError, match="sha256"):
        load_catalog(write_catalog(tmp_path, sha256="0" * 64))
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_health_music.py -q`

Expected: FAIL because `health_music` does not exist.

- [ ] **Step 3: Implement catalog loading through `bgm.resolve_bgm_file`**

Require exact fields, unique IDs, supported moods, valid SHA-256 and a non-empty rights note. Never accept an arbitrary absolute path from catalog JSON.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_music.py test/services/test_bgm.py -q`

Expected: PASS.

```bash
git add app/services/health_music.py test/services/test_health_music.py resource/songs/catalog.example.json
git commit -m "feat: validate local health music catalog"
```

### Task 2: Select music deterministically for a daily batch

**Files:**
- Modify: `app/services/health_music.py`
- Modify: `test/services/test_health_music.py`

**Interfaces:**
- Consumes: `select_track(catalog: MusicCatalog, mood: str, risk_level: str, used_track_ids: Collection[str], seed: str) -> MusicSelection | None`
- Produces: `MusicSelection(track_id, resolved_path, volume, fade_in_seconds, fade_out_seconds, confidence)`

- [ ] **Step 1: Add selection and no-match tests**

```python
selection = select_track(CATALOG, mood="warning", risk_level="yellow", used_track_ids={"warning-01"}, seed="2026-08-24/3")
assert selection.track_id == "warning-02"
assert 0.08 <= selection.volume <= 0.15

assert select_track(CALM_ONLY, mood="warning", risk_level="yellow", used_track_ids=set(), seed="x") is None
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_health_music.py -q`

Expected: FAIL because `select_track` is absent.

- [ ] **Step 3: Implement stable matching**

Filter by mood and risk first, exclude used tracks when possible, then choose by SHA-256 of `seed + track_id`. Do not use process-randomized `hash()`.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_music.py -q`

Expected: PASS.

```bash
git add app/services/health_music.py test/services/test_health_music.py
git commit -m "feat: match local music to health videos"
```

### Task 3: Expose catalog auditing and episode receipts

**Files:**
- Create: `09_泛健康日更/scripts/audit_health_music.py`
- Create: `test/services/test_audit_health_music_cli.py`
- Modify: `09_泛健康日更/scripts/build_card_episode.py`

**Interfaces:**
- Consumes: `audit_health_music.py --catalog <path>`
- Produces: JSON audit with valid/invalid tracks; render receipt includes selected track, rights note hash, volume and fallback reason

- [ ] **Step 1: Write CLI and receipt tests**

```python
result = run_audit("--catalog", catalog)
assert json.loads(result.stdout)["valid_track_count"] == 10
assert receipt["music"]["volume"] == 0.12
assert receipt["music"]["rights_note_sha256"]
```

- [ ] **Step 2: Verify failure**

Run: `pytest test/services/test_audit_health_music_cli.py test/services/test_build_card_episode_cli.py -q`

Expected: FAIL because audit CLI and receipt fields are absent.

- [ ] **Step 3: Implement audit and receipt wiring**

The episode builder accepts `--music-catalog` and `--music-mood`; if selection returns `None`, it records `fallback_reason=low_confidence` and generates voice-only output.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_audit_health_music_cli.py test/services/test_build_card_episode_cli.py test/services/test_bgm.py -q`

Expected: PASS.

```bash
git add 09_泛健康日更/scripts/audit_health_music.py 09_泛健康日更/scripts/build_card_episode.py test/services/test_audit_health_music_cli.py test/services/test_build_card_episode_cli.py
git commit -m "feat: audit and apply health background music"
```

