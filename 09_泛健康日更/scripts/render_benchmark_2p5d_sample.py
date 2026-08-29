from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.benchmark_2p5d_sample import (  # noqa: E402
    Sample2p5dError,
    build_sample,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="离线生成哈希绑定的2.5D泛健康真人声音审核样片"
    )
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--voice-manifest", required=True)
    parser.add_argument("--voice", required=True)
    parser.add_argument("--asset", required=True)
    parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        response = build_sample(
            catalog_path=Path(args.catalog),
            voice_manifest_path=Path(args.voice_manifest),
            voice_path=Path(args.voice),
            asset_path=Path(args.asset),
            output_dir=Path(args.output),
        )
    except (Sample2p5dError, OSError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(response, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
