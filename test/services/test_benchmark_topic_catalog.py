from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.benchmark_topic_catalog import CatalogValidationError, load_benchmark_catalog, rank_topics


def _catalog(topics: list[dict[str, object]]) -> dict[str, object]:
    return {"schema": "benchmark-topic-catalog-v1", "topics": topics}


def _topic(**changes: object) -> dict[str, object]:
    topic: dict[str, object] = {
        "title": "体重突然上涨是否等于长胖",
        "duration": "00:46",
        "public_metric": 128000,
        "abstract_topic": "短期体重变化的日常观察角度",
        "source_label": "公开账号页可见条目",
        "observed_at": "2026-08-24T16:00:00+08:00",
    }
    topic.update(changes)
    return topic


def _write(path: Path, payload: dict[str, object]) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_load_rejects_schema_and_missing_required_public_metadata(tmp_path: Path) -> None:
    """Catches accepting arbitrary catalog shapes or incomplete public records."""
    invalid_schema = _write(tmp_path / "bad-schema.json", {"schema": "v0", "topics": []})
    missing_duration = _write(
        tmp_path / "missing-duration.json", _catalog([_topic() | {"duration": None}])
    )

    with pytest.raises(CatalogValidationError, match="schema"):
        load_benchmark_catalog(invalid_schema)
    with pytest.raises(CatalogValidationError, match="duration"):
        load_benchmark_catalog(missing_duration)


def test_load_requires_an_offset_aware_source_observation_timestamp(tmp_path: Path) -> None:
    """Catches accepting a source record whose observation time cannot be audited."""
    naive_timestamp = _write(
        tmp_path / "naive.json", _catalog([_topic(observed_at="2026-08-24T16:00:00")])
    )

    with pytest.raises(CatalogValidationError, match="observed_at"):
        load_benchmark_catalog(naive_timestamp)


def test_load_rejects_normalized_duplicate_titles(tmp_path: Path) -> None:
    """Catches keeping the same observed title twice after whitespace normalization."""
    duplicate = _write(
        tmp_path / "duplicate.json",
        _catalog([_topic(), _topic(title="  体重 突然 上涨 是否 等于 长胖  ")]),
    )

    with pytest.raises(CatalogValidationError, match="duplicate"):
        load_benchmark_catalog(duplicate)


def test_rank_orders_safe_topics_by_numeric_public_metric_then_normalized_title(
    tmp_path: Path,
) -> None:
    """Catches lexicographic metric ordering or nondeterministic ties."""
    catalog_path = _write(
        tmp_path / "ranked.json",
        _catalog(
            [
                _topic(title="B 观察", public_metric=9),
                _topic(title="A观察", public_metric=12),
                _topic(title="C观察", public_metric=12),
            ]
        ),
    )

    ranked = rank_topics(load_benchmark_catalog(catalog_path))

    assert [topic.title for topic in ranked] == ["A观察", "C观察", "B 观察"]


def test_load_rejects_media_urls_and_rank_excludes_medical_red_risk_topics(
    tmp_path: Path,
) -> None:
    """Catches retaining media locations or allowing unsafe topics into selection."""
    media_url = _write(
        tmp_path / "media.json",
        _catalog([_topic(source_label="https://example.test/benchmark.mp4")]),
    )
    safe_and_risky = _write(
        tmp_path / "risks.json",
        _catalog(
            [
                _topic(title="体重突然上涨是否等于长胖", public_metric=10),
                _topic(
                    title="保证七天快速减重",
                    abstract_topic="承诺快速减重效果",
                    public_metric=999999,
                ),
            ]
        ),
    )

    with pytest.raises(CatalogValidationError, match="media URL"):
        load_benchmark_catalog(media_url)

    ranked = rank_topics(load_benchmark_catalog(safe_and_risky))
    assert [topic.title for topic in ranked] == ["体重突然上涨是否等于长胖"]
    assert ranked[0].risk_flags == ()


@pytest.mark.parametrize(
    "media_location",
    ("ｈｔｔｐｓ://media.example.test/clip.mp4", "h\u200bttps://media.example.test/clip.mp4"),
)
def test_load_rejects_unicode_normalized_media_locations(
    tmp_path: Path, media_location: str
) -> None:
    """Catches full-width and format-control URL evasion in retained catalog text."""
    catalog_path = _write(
        tmp_path / "unicode-media.json", _catalog([_topic(abstract_topic=media_location)])
    )

    with pytest.raises(CatalogValidationError, match="media URL"):
        load_benchmark_catalog(catalog_path)


@pytest.mark.parametrize(
    "field",
    ("title", "duration", "abstract_topic", "source_label", "observed_at"),
)
@pytest.mark.parametrize(
    "media_location",
    (
        "//cdn.example.test/benchmark.mp4",
        "www.example.test/benchmark.mp4",
        "s3://bucket/benchmark.mp4",
        "ipfs://cid/benchmark.mp4",
        "data:video/mp4;base64,AA==",
    ),
)
def test_load_rejects_non_http_media_locations_in_every_text_field(
    tmp_path: Path, field: str, media_location: str
) -> None:
    """Catches URI-based benchmark-media locations that bypass HTTP URL checks."""
    catalog_path = _write(
        tmp_path / "non-http-media.json", _catalog([_topic(**{field: media_location})])
    )

    with pytest.raises(CatalogValidationError, match="media URL"):
        load_benchmark_catalog(catalog_path)


@pytest.mark.parametrize(
    "media_location",
    (
        "abcdefghijklmnopqrstuvwxyzabcdefg://bucket/benchmark.mp4",
        "data:video/" + "x" * 129 + ",AA==",
    ),
)
def test_load_rejects_media_locations_beyond_previous_length_caps(
    tmp_path: Path, media_location: str
) -> None:
    """Catches bypasses caused by arbitrary scheme and data-header length limits."""
    catalog_path = _write(
        tmp_path / "long-media-location.json",
        _catalog([_topic(source_label=media_location)]),
    )

    with pytest.raises(CatalogValidationError, match="media URL"):
        load_benchmark_catalog(catalog_path)


@pytest.mark.parametrize("source_label", ("公开记录：日常观察", "公开记录:日常观察"))
def test_load_allows_ordinary_chinese_text_with_a_colon(
    tmp_path: Path, source_label: str
) -> None:
    """Catches treating ordinary punctuation as a URI scheme."""
    catalog_path = _write(
        tmp_path / "ordinary-text.json", _catalog([_topic(source_label=source_label)])
    )

    assert load_benchmark_catalog(catalog_path).topics[0].source_label == source_label


def test_observed_seed_keeps_only_safe_topics_and_ranks_by_public_metric() -> None:
    """Catches admitting the seasonal efficacy claim despite its higher public metric."""
    seed = (
        Path(__file__).parents[2]
        / "09_泛健康日更"
        / "benchmark"
        / "心上解忧铺减脂观"
        / "public-topic-catalog-v1.json"
    )

    ranked = rank_topics(load_benchmark_catalog(seed))

    assert [topic.public_metric for topic in ranked] == [326, 92]
    assert [topic.duration_seconds for topic in ranked] == [56, 75]
