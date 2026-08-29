# Health Trend Intelligence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert isolated MediaCrawler JSONL exports into a dated, evidence-backed daily top-five topic package with the approved 2+2+1 quota and fail-closed medical-risk handling.

**Architecture:** Add a pure ranking service that has no crawler or rendering dependencies, then wrap it in one CLI that reads only explicitly supplied export directories. The CLI emits a versioned topic input for the existing health batch and a separate review report; raw URLs and media download fields never cross the boundary.

**Tech Stack:** Python 3.11+, standard library dataclasses/json/pathlib, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-daily-health-trend-card-video-system-design.md`

## Global Constraints

- Daily selection is 2 weight-loss/fat-loss topics + 2 chronic-disease topics + 1 best remaining qualified topic.
- Recency score is based on content publication time, never crawler modification time.
- Platform metrics are normalized within platform before cross-platform comparison.
- Raw media URLs, download URLs, identity fields, cookies and tokens never enter the approved exchange.
- Medical risk is independent of trend score; red-risk topics cannot enter production.
- No automatic publishing.

---

### Task 1: Normalize crawler records into safe candidates

**Files:**
- Create: `app/services/health_trend_ranker.py`
- Test: `test/services/test_health_trend_ranker.py`

**Interfaces:**
- Consumes: `normalize_record(platform: str, payload: Mapping[str, object], collected_at: datetime) -> TrendSignal`
- Produces: immutable `TrendSignal(platform, content_id, topic, category, published_at, collected_at, interactions, source_keyword)`

- [ ] **Step 1: Write the failing normalization tests**

```python
def test_normalize_douyin_uses_create_time_and_drops_download_urls():
    signal = normalize_record("douyin", {"aweme_id": "1", "title": "饭后走路", "create_time": 1722331038, "liked_count": "12", "video_download_url": "secret"}, NOW)
    assert signal.published_at.timestamp() == 1722331038
    assert not hasattr(signal, "video_download_url")

def test_normalize_rejects_missing_publication_time():
    with pytest.raises(TrendRankingError, match="published_at_missing"):
        normalize_record("douyin", {"aweme_id": "1", "title": "饭后走路"}, NOW)
```

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `pytest test/services/test_health_trend_ranker.py -q`

Expected: FAIL because `health_trend_ranker` does not exist.

- [ ] **Step 3: Implement the immutable input model and strict platform adapters**

```python
@dataclass(frozen=True)
class TrendSignal:
    platform: str
    content_id: str
    topic: str
    category: Literal["weight", "chronic", "wellness"]
    published_at: datetime
    collected_at: datetime
    interactions: Mapping[str, int]
    source_keyword: str
```

Reject missing identifiers, titles, publication timestamps, negative metrics and unsupported platforms. Parse only allow-listed fields.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_trend_ranker.py -q`

Expected: PASS.

```bash
git add app/services/health_trend_ranker.py test/services/test_health_trend_ranker.py
git commit -m "feat: normalize health trend signals"
```

### Task 2: Score, deduplicate and apply the 2+2+1 quota

**Files:**
- Modify: `app/services/health_trend_ranker.py`
- Modify: `test/services/test_health_trend_ranker.py`

**Interfaces:**
- Consumes: `rank_candidates(signals: Sequence[TrendSignal], now: datetime, recent_topics: Collection[str]) -> list[RankedTopic]`
- Produces: `select_daily_top_five(ranked: Sequence[RankedTopic]) -> DailySelection`

- [ ] **Step 1: Add tests for platform normalization, recency and quota fallback**

```python
def test_top_five_enforces_two_weight_two_chronic_one_open_slot():
    selected = select_daily_top_five(RANKED_FIXTURE)
    assert [x.category for x in selected.topics].count("weight") >= 2
    assert [x.category for x in selected.topics].count("chronic") >= 2
    assert len(selected.topics) == 5

def test_red_medical_risk_is_ineligible_even_with_high_score():
    selected = select_daily_top_five([RED_HIGH_SCORE, *SAFE_FIXTURES])
    assert RED_HIGH_SCORE.topic not in {x.topic for x in selected.topics}
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest test/services/test_health_trend_ranker.py -q`

Expected: FAIL because ranking and quota functions are absent.

- [ ] **Step 3: Implement explicit scoring and deterministic tie-breaking**

```python
score = (
    recency_score * 0.25
    + velocity_score * 0.20
    + cross_platform_score * 0.15
    + intent_score * 0.15
    + video_fit_score * 0.10
    + account_fit_score * 0.10
    + novelty_score * 0.05
    - risk_penalty
)
```

Use normalized topic text for deduplication, stable sorting by `(-score, -published_at.timestamp(), topic)`, and an explicit `missing_quota_reason` when a category lacks qualified topics.

- [ ] **Step 4: Run tests and commit**

Run: `pytest test/services/test_health_trend_ranker.py -q`

Expected: PASS.

```bash
git add app/services/health_trend_ranker.py test/services/test_health_trend_ranker.py
git commit -m "feat: rank daily health topics"
```

### Task 3: Build the safe daily selection CLI

**Files:**
- Create: `09_泛健康日更/scripts/build_daily_trend_selection.py`
- Create: `test/services/test_daily_trend_selection_cli.py`
- Modify: `09_泛健康日更/data/trend-intelligence/README.md`

**Interfaces:**
- Consumes: `--douyin-jsonl`, `--xiaohongshu-jsonl`, `--date`, `--output`, optional later platform arguments
- Produces: `health-topic-input-v1.json`, `daily-ranking-v1.json`, `daily-review-v1.md`

- [ ] **Step 1: Add a CLI test using tiny JSONL fixtures**

```python
result = subprocess.run([PYTHON, str(CLI), "--date", "2026-08-24", "--douyin-jsonl", str(dy), "--xiaohongshu-jsonl", str(xhs), "--output", str(out)], capture_output=True, text=True)
assert result.returncode == 0
payload = json.loads((out / "health-topic-input-v1.json").read_text("utf-8"))
assert payload["schema"] == "health-topic-input-v1"
assert len(payload["topics"]) == 5
assert "video_download_url" not in json.dumps(payload)
```

- [ ] **Step 2: Verify the CLI test fails**

Run: `pytest test/services/test_daily_trend_selection_cli.py -q`

Expected: FAIL because the CLI does not exist.

- [ ] **Step 3: Implement atomic output and fail-closed exit codes**

The CLI must write to a sibling temporary directory, validate all three outputs, then rename once. Exit `2` for invalid input, `3` for insufficient qualified candidates and `4` for unsafe output.

- [ ] **Step 4: Run trend and exchange tests**

Run: `pytest test/services/test_daily_trend_selection_cli.py test/services/test_health_trend_ranker.py test/services/test_health_trend_exchange.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add 09_泛健康日更/scripts/build_daily_trend_selection.py 09_泛健康日更/data/trend-intelligence/README.md test/services/test_daily_trend_selection_cli.py
git commit -m "feat: build daily health trend selection"
```

