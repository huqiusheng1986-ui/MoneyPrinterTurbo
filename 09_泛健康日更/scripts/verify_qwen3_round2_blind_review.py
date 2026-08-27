"""Read-only validation command for the Qwen3 round-two blind-review files."""

from __future__ import annotations

import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.qwen3_round2_review import (  # noqa: E402
    Qwen3Round2ReviewError,
    validate_blind_review_packet,
)


PACKAGE_ROOT = (
    PROJECT_ROOT
    / "09_泛健康日更"
    / "work"
    / "benchmark-replica-v1"
    / "voice-auditions"
    / "qwen3-round2"
)


def main() -> int:
    try:
        receipt = validate_blind_review_packet(PACKAGE_ROOT, project_root=PROJECT_ROOT)
    except (OSError, Qwen3Round2ReviewError) as exc:
        print(f"blind review validation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
