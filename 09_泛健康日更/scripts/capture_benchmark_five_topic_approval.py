#!/usr/bin/env python3
"""固化当前五题医学批准，并创建可断点续跑的本地草稿生产批次。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_five_topic_production import (  # noqa: E402
    FiveTopicProductionError,
    initialize_production_batch,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approval-statement", required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--reviewed-at", required=True)
    args = parser.parse_args(argv)
    try:
        result = initialize_production_batch(
            review_root=args.review_root,
            output_root=args.output,
            approval_statement=args.approval_statement,
            reviewer=args.reviewer,
            reviewed_at=args.reviewed_at,
        )
    except (FiveTopicProductionError, OSError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
