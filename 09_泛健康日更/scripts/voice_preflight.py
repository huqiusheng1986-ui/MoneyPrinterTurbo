"""Create a local-only, hash-bound IndexTTS narration plan without generating audio."""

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

from app.services.authorized_voice import (  # noqa: E402
    VoiceAssetError,
    build_narration_job,
)


DEFAULT_MANIFEST = (
    PROJECT_ROOT / "09_泛健康日更" / "benchmark" / "authorized-voice-manifest-v1.json"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="仅本地检查已授权 IndexTTS-2.5 参考音频并生成旁白合同"
    )
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--reference-root", required=True)
    parser.add_argument("--script-file", required=True)
    parser.add_argument("--engine")
    parser.add_argument("--reference-id", choices=("take05", "take04"), default="take05")
    parser.add_argument("--backup-reason")
    return parser


def _response(job) -> dict[str, object]:
    """Keep stdout non-sensitive: no audio bytes and no filesystem source path."""
    return {
        "schema": job.schema,
        "status": job.status,
        "blocked": job.blocked,
        "todo": job.todo,
        "narration_job_sha256": job.job_sha256,
        "script_sha256": job.script_sha256,
        "voice_manifest_sha256": job.voice_manifest_sha256,
        "engine": job.engine,
        "reference_id": job.reference_id,
        "reference_sha256": job.reference_sha256,
        "backup_reason": job.backup_reason,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        script = Path(args.script_file).read_bytes()
        job = build_narration_job(
            args.manifest,
            script=script,
            reference_root=args.reference_root,
            project_root=PROJECT_ROOT,
            engine=args.engine,
            reference_id=args.reference_id,
            backup_reason=args.backup_reason,
            runtime_available=False,
        )
    except (OSError, VoiceAssetError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(_response(job), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
