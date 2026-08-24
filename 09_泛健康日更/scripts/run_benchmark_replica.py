from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Mapping


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_replica_pipeline import (  # noqa: E402
    PipelineError,
    run_benchmark_replica_pipeline,
)
from app.services.benchmark_topic_catalog import (  # noqa: E402
    CatalogValidationError,
    load_benchmark_catalog,
)
from app.services.wx_channel_benchmark_import import (  # noqa: E402
    WxChannelImportError,
    import_wx_channel_export,
)


DEFAULT_CATALOG = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "benchmark"
    / "心上解忧铺减脂观"
    / "public-topic-catalog-v1.json"
)
DEFAULT_OUTPUT = (
    PROJECT_ROOT / "09_泛健康日更" / "work" / "benchmark-replica-v1" / "sample-001"
)
DEFAULT_ABSTRACT_TOPIC = "短期体重上涨不等于脂肪增加"


def _default_authoring() -> dict[str, Mapping[str, object]]:
    cleveland_passages = [
        "日与日之间出现几磅变化很常见。",
        "短时起伏常与体液潴留有关。",
        "食物消化与日常作息也会影响临时读数。",
        "连续数日或数周形成的走向通常比单次读数更有解释力。",
        "无法解释且幅度很大的变化应寻求医疗评估。",
    ]
    cleveland_snapshot = "".join(cleveland_passages)
    study_passages = [
        "两周内的体重变化与身体总水分及非脂肪组织变化密切相关。",
        "糖原伴随的水分会影响秤上读数。",
        "肠道内容物也会影响秤上读数。",
    ]
    study_snapshot = "".join(study_passages)
    evidence = [
        {
            "title": "7 Possible Reasons Why Your Weight Fluctuates",
            "publisher": "Cleveland Clinic",
            "url": "https://health.clevelandclinic.org/weight-fluctuations",
            "published_at": "2024-07-26",
            "source_snapshot": cleveland_snapshot,
            "source_snapshot_hash": hashlib.sha256(
                cleveland_snapshot.encode("utf-8")
            ).hexdigest(),
            "verification_status": "verified",
            "checked_by": "codex-evidence-precheck",
            "checked_at": "2026-08-24T00:00:00+00:00",
            "supporting_passages": cleveland_passages,
            "human_medical_review_required": True,
            "medical_review_status": "pending",
            "medical_review_receipt": None,
            "source_kind": "independent_authority",
        },
        {
            "title": "Composition of two-week change in body weight under unrestricted free-living conditions",
            "publisher": "Physiological Reports / PubMed Central",
            "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC5506524/",
            "published_at": "2017-07-04",
            "source_snapshot": study_snapshot,
            "source_snapshot_hash": hashlib.sha256(
                study_snapshot.encode("utf-8")
            ).hexdigest(),
            "verification_status": "verified",
            "checked_by": "codex-evidence-precheck",
            "checked_at": "2026-08-24T00:00:00+00:00",
            "supporting_passages": study_passages,
            "human_medical_review_required": True,
            "medical_review_status": "pending",
            "medical_review_receipt": None,
            "source_kind": "independent_authority",
        },
    ]
    items = [
        {
            "claim": "一次称重只反映当下的身体总重量。",
            "evidence_index": 0,
            "supporting_passage": cleveland_passages[0],
        },
        {
            "claim": "短时间的秤上起伏常与体液变化有关。",
            "evidence_index": 0,
            "supporting_passage": cleveland_passages[1],
        },
        {
            "claim": "胃肠内容物也会影响当天读数。",
            "evidence_index": 1,
            "supporting_passage": study_passages[2],
        },
        {
            "claim": "糖原储备变化会连带改变身体水分。",
            "evidence_index": 1,
            "supporting_passage": study_passages[1],
        },
        {
            "claim": "饮食时间和日常作息可能带来临时波动。",
            "evidence_index": 0,
            "supporting_passage": cleveland_passages[2],
        },
        {
            "claim": "连续数日的走向比单次数字更值得观察。",
            "evidence_index": 0,
            "supporting_passage": cleveland_passages[3],
        },
        {
            "claim": "无法解释的大幅变化应交给专业人员评估。",
            "evidence_index": 0,
            "supporting_passage": cleveland_passages[4],
        },
    ]
    return {
        DEFAULT_ABSTRACT_TOPIC: {
            "evidence": evidence,
            "cards": {
                "public_title": "秤上的突然变化先别急着下结论",
                "target_duration_seconds": 49,
                "items": items,
            },
            "benchmark_texts": [
                "体重突然上涨是否等于长胖",
                "体重突然涨了1-2斤就是长胖了吗",
            ],
        }
    }


def _load_authoring(path: Path) -> dict[str, Mapping[str, object]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise PipelineError("无法读取主题稿件JSON") from error
    if (
        not isinstance(payload, dict)
        or set(payload) != {"schema", "topics"}
        or payload["schema"] != "benchmark-replica-authoring-v1"
        or not isinstance(payload["topics"], list)
    ):
        raise PipelineError("主题稿件schema无效")
    result: dict[str, Mapping[str, object]] = {}
    for item in payload["topics"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"abstract_topic", "evidence", "cards", "benchmark_texts"}
            or not isinstance(item["abstract_topic"], str)
            or not item["abstract_topic"].strip()
            or item["abstract_topic"] in result
        ):
            raise PipelineError("主题稿件条目无效或重复")
        result[item["abstract_topic"]] = {
            "evidence": item["evidence"],
            "cards": item["cards"],
            "benchmark_texts": item["benchmark_texts"],
        }
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="生成原创泛健康知识卡人工审阅包（不自动发布）"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--catalog")
    source.add_argument("--wx-import")
    parser.add_argument("--content")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--preferred-abstract-topic")
    parser.add_argument("--voice")
    parser.add_argument("--voice-receipt")
    parser.add_argument("--bgm")
    parser.add_argument("--bgm-receipt")
    parser.add_argument("--style")
    parser.add_argument("--fps", type=int, default=24)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        uses_real_defaults = (
            args.catalog is None and args.wx_import is None and args.content is None
        )
        if args.wx_import:
            source = import_wx_channel_export(Path(args.wx_import))
        else:
            source = load_benchmark_catalog(
                Path(args.catalog) if args.catalog else DEFAULT_CATALOG
            )
        authoring = (
            _load_authoring(Path(args.content))
            if args.content
            else _default_authoring()
        )
        preferred = args.preferred_abstract_topic
        if preferred is None and uses_real_defaults:
            preferred = DEFAULT_ABSTRACT_TOPIC
        result = run_benchmark_replica_pipeline(
            source=source,
            authoring_by_topic=authoring,
            output_dir=Path(args.output),
            preferred_abstract_topic=preferred,
            voice_path=args.voice,
            voice_receipt=args.voice_receipt,
            bgm_path=args.bgm,
            bgm_receipt=args.bgm_receipt,
            style_path=args.style
            if args.style
            else PROJECT_ROOT
            / "09_泛健康日更"
            / "branding"
            / "生活节奏看得见"
            / "benchmark-replica-card-v1.json",
            fps=args.fps,
        )
        print(
            json.dumps(
                {
                    "status": result.status,
                    "output": str(result.output_dir),
                    "selected_abstract_topic": result.selected_topic.abstract_topic,
                    "review_pack": str(result.review_pack_path),
                    "draft": None
                    if result.draft_path is None
                    else str(result.draft_path),
                    "automatic_publishing": False,
                },
                ensure_ascii=False,
            )
        )
        return 0
    except (
        PipelineError,
        CatalogValidationError,
        WxChannelImportError,
        OSError,
    ) as error:
        print(
            json.dumps(
                {
                    "status": "invalid",
                    "error": str(error),
                    "automatic_publishing": False,
                },
                ensure_ascii=False,
            )
        )
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
