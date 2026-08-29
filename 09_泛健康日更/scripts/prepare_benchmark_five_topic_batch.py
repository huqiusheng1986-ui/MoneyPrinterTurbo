#!/usr/bin/env python3
"""生成已确认五题的医学审核交接包，不制作或发布视频。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_five_topic_batch import (  # noqa: E402
    BenchmarkFiveTopicBatchError,
    prepare_review_pack,
)
from app.services.health_content import HealthContentError  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = prepare_review_pack(args.catalog, args.batch, args.output)
    except (BenchmarkFiveTopicBatchError, HealthContentError, OSError) as exc:
        print(
            json.dumps(
                {"status": "invalid", "message": str(exc)}, ensure_ascii=False
            )
        )
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
