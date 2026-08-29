"""批准并生产五条原创2.5D减脂知识审核草稿的安全合同。"""

from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
from typing import Any, Callable, Mapping, Sequence
import unicodedata
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FONT_REGULAR = PROJECT_ROOT / "resource" / "fonts" / "MicrosoftYaHeiNormal.ttc"
FONT_BOLD = PROJECT_ROOT / "resource" / "fonts" / "MicrosoftYaHeiBold.ttc"
WORK_CANVAS = (540, 960)
VIDEO_VERSION = "video-v03"
ASR_VERSION = "asr-v02"


APPROVAL_STATEMENT = (
    "批准本批次 HC20260829-001 至 HC20260829-005 的医学内容，审核者：胡秋生"
)
APPROVED_REVIEWER = "胡秋生"
APPROVAL_SCOPE = "仅批准已绑定的五条原创稿进入本地审核草稿生产；改稿必须重新审核。"
EXPECTED_CONTENT_IDS = tuple(f"HC20260829-{index:03d}" for index in range(1, 6))
AI_DISCLOSURE = "本视频使用人工智能合成配音。"
VOICE_DIRECTION = (
    "原创的中年中文男声，低而温和，稳定、随和、可信，像在跟一个熟人解释生活里的健康常识，"
    "不是照稿念。开头带一点关切；转折前后留短停顿；列举时自然分组；结尾提醒稍慢、克制收住。"
    "避免新闻主播、广告推销、夸张表演或模仿任何真人。"
)


class FiveTopicProductionError(ValueError):
    """五题生产输入、批准或制品不安全。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise FiveTopicProductionError(f"无法读取制品: {path}") from exc
    return digest.hexdigest()


def _is_reparse(path: Path) -> bool:
    try:
        details = path.lstat()
    except OSError:
        return False
    return path.is_symlink() or bool(
        getattr(details, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _reject_reparse_chain(path: Path, *, include_leaf: bool = True) -> None:
    absolute = path.absolute()
    candidates = list(absolute.parents)
    candidates.reverse()
    if include_leaf:
        candidates.append(absolute)
    for candidate in candidates:
        if candidate.exists() and _is_reparse(candidate):
            raise FiveTopicProductionError(f"路径包含符号链接或重解析点: {candidate}")


def _load_json(path: Path, label: str) -> dict[str, Any]:
    _reject_reparse_chain(path)
    if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
        raise FiveTopicProductionError(f"{label}不存在或大小异常")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FiveTopicProductionError(f"{label}不是有效UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise FiveTopicProductionError(f"{label}根节点必须是对象")
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _validate_iso_timestamp(value: str) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise FiveTopicProductionError("医学审核时间必须是带时区的ISO时间")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise FiveTopicProductionError("医学审核时间必须是带时区的ISO时间") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FiveTopicProductionError("医学审核时间必须包含时区")
    return value


def _safe_review_artifact(review_root: Path, relative: str) -> Path:
    candidate_path = Path(relative)
    windows_path = PureWindowsPath(relative)
    if (
        candidate_path.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or any(part in {"", ".", ".."} for part in candidate_path.parts)
    ):
        raise FiveTopicProductionError("审核包制品路径不安全")
    candidate = review_root / candidate_path
    _reject_reparse_chain(candidate)
    try:
        candidate.resolve(strict=True).relative_to(review_root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise FiveTopicProductionError("审核包制品路径越界") from exc
    if not candidate.is_file():
        raise FiveTopicProductionError("审核包制品缺失")
    return candidate


def safe_package_artifact(package_root: Path, relative: str) -> Path:
    """只返回包内常规文件，拒绝穿越、符号链接和 Windows 重解析点。"""
    package_root = Path(package_root).absolute()
    relative_path = Path(relative)
    windows_path = PureWindowsPath(relative)
    if (
        relative_path.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or any(part in {"", ".", ".."} for part in relative_path.parts)
    ):
        raise FiveTopicProductionError("包内制品路径越界")
    _reject_reparse_chain(package_root)
    if not package_root.is_dir():
        raise FiveTopicProductionError("制品包不存在")
    candidate = package_root / relative_path
    _reject_reparse_chain(candidate)
    try:
        resolved_root = package_root.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(resolved_root)
        details = resolved.stat()
    except (OSError, ValueError) as exc:
        raise FiveTopicProductionError("包内制品路径越界或不存在") from exc
    if not stat.S_ISREG(details.st_mode) or _is_reparse(candidate):
        raise FiveTopicProductionError("包内制品必须是非链接的常规文件")
    return candidate


def promote_validated_directory(
    *,
    staging: Path,
    destination: Path,
    validate_staging: Callable[[Path], Any],
    after_promote: Callable[[], None] | None = None,
) -> Any:
    """先验证再提升；提升后状态更新失败时原子回滚到暂存目录。"""
    staging = Path(staging).absolute()
    destination = Path(destination).absolute()
    if (
        staging.parent != destination.parent
        or not staging.is_dir()
        or staging.is_symlink()
        or destination.exists()
    ):
        raise FiveTopicProductionError("原子提交目录无效")
    validated = validate_staging(staging)
    os.replace(staging, destination)
    try:
        if after_promote is not None:
            after_promote()
    except BaseException:
        try:
            if destination.exists() and not staging.exists():
                os.replace(destination, staging)
        except OSError as rollback_error:
            raise FiveTopicProductionError(
                "状态更新失败且已提升制品无法回滚，需人工恢复"
            ) from rollback_error
        raise
    return validated


def _validate_review_pack(review_root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    review_root = review_root.absolute()
    _reject_reparse_chain(review_root)
    if not review_root.is_dir():
        raise FiveTopicProductionError("医学审核包不存在")
    receipts_path = review_root / "artifact-receipts-v1.json"
    receipts = _load_json(receipts_path, "制品完整性清单")
    if receipts.get("schema") != "artifact-receipts-v1" or not isinstance(
        receipts.get("artifacts"), list
    ):
        raise FiveTopicProductionError("医学审核包完整性清单无效")
    seen: set[str] = set()
    for artifact in receipts["artifacts"]:
        if not isinstance(artifact, Mapping) or set(artifact) != {
            "path",
            "sha256",
            "bytes",
        }:
            raise FiveTopicProductionError("医学审核包完整性记录无效")
        relative = artifact["path"]
        if not isinstance(relative, str) or relative in seen:
            raise FiveTopicProductionError("医学审核包完整性记录重复")
        seen.add(relative)
        candidate = _safe_review_artifact(review_root, relative)
        if (
            not isinstance(artifact["bytes"], int)
            or isinstance(artifact["bytes"], bool)
            or candidate.stat().st_size != artifact["bytes"]
            or sha256_file(candidate) != artifact["sha256"]
        ):
            raise FiveTopicProductionError(f"医学审核包哈希或完整性不匹配: {relative}")

    handoff = _load_json(
        review_root / "medical-review-handoff-v1.json", "医学审核交接"
    )
    items = handoff.get("items")
    if (
        handoff.get("schema")
        != "benchmark-five-topic-medical-review-handoff-v1"
        or handoff.get("batch_id") != "HB20260829"
        or handoff.get("status") != "medical_review_pending"
        or handoff.get("reviewer_requested") != APPROVED_REVIEWER
        or handoff.get("approval_record_present") is not False
        or handoff.get("distribution_capability_absent") is not True
        or not isinstance(items, list)
        or [item.get("content_id") for item in items if isinstance(item, Mapping)]
        != list(EXPECTED_CONTENT_IDS)
    ):
        raise FiveTopicProductionError("医学审核交接范围已变更")
    return receipts, handoff


def _approval_items(review_root: Path, handoff: Mapping[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for handoff_item in handoff["items"]:
        content_id = handoff_item["content_id"]
        topic_root = review_root / "topics" / content_id
        script = _safe_review_artifact(
            review_root, f"topics/{content_id}/narration-script-v01.txt"
        )
        manifest = _load_json(topic_root / "manifest-v01.json", "医学内容清单")
        if (
            manifest.get("content_id") != content_id
            or manifest.get("batch_id") != "HB20260829"
            or manifest.get("medical_review", {}).get("status") != "pending"
            or manifest.get("medical_review", {}).get("reviewer") != ""
        ):
            raise FiveTopicProductionError("待批医学内容清单已变更")
        result.append(
            {
                "content_id": content_id,
                "topic": manifest["topic"],
                "source_topic_id": handoff_item["source_topic_id"],
                "script_sha256": sha256_file(script),
                "manifest_sha256": sha256_file(topic_root / "manifest-v01.json"),
                "evidence_sha256": sha256_file(topic_root / "evidence-v01.json"),
                "storyboard_sha256": sha256_file(
                    topic_root / "storyboard-outline-v01.json"
                ),
            }
        )
    return result


def _expected_result(output_root: Path) -> dict[str, Any]:
    return {
        "status": "approved_for_draft_production",
        "batch_id": "HB20260829",
        "item_count": 5,
        "output": str(output_root.resolve()),
        "next_action": "使用已选试听-02原创合成声线生成5条本地配音",
    }


def _validate_initialized_batch(
    review_root: Path,
    output_root: Path,
    *,
    approval_statement: str,
    reviewer: str,
    reviewed_at: str,
) -> dict[str, Any]:
    _, handoff = _validate_review_pack(review_root)
    approval = _load_json(output_root / "medical-approval-v1.json", "医学批准记录")
    status = _load_json(output_root / "batch-status-v1.json", "生产批次状态")
    expected_items = _approval_items(review_root, handoff)
    if (
        approval.get("schema") != "benchmark-five-topic-medical-approval-v1"
        or approval.get("batch_id") != "HB20260829"
        or approval.get("status") != "approved_for_draft_production"
        or reviewer != APPROVED_REVIEWER
        or approval.get("reviewer") != APPROVED_REVIEWER
        or approval.get("reviewed_at") != reviewed_at
        or _validate_iso_timestamp(reviewed_at) != reviewed_at
        or approval_statement != APPROVAL_STATEMENT
        or approval.get("approval_statement") != APPROVAL_STATEMENT
        or approval.get("approval_statement_sha256")
        != hashlib.sha256(APPROVAL_STATEMENT.encode("utf-8")).hexdigest()
        or approval.get("attestation_method") != "explicit_current_user_message"
        or approval.get("cryptographic_signature_present") is not False
        or approval.get("review_handoff_sha256")
        != sha256_file(review_root / "medical-review-handoff-v1.json")
        or approval.get("review_artifact_receipts_sha256")
        != sha256_file(review_root / "artifact-receipts-v1.json")
        or approval.get("scope") != APPROVAL_SCOPE
        or approval.get("distribution_capability_absent") is not True
        or approval.get("items") != expected_items
    ):
        raise FiveTopicProductionError("已有医学批准记录与当前请求不一致")
    if (
        status.get("schema") != "benchmark-five-topic-production-status-v1"
        or status.get("batch_id") != "HB20260829"
        or status.get("medical_approval") != "approved"
        or status.get("medical_approval_receipt_sha256")
        != sha256_file(output_root / "medical-approval-v1.json")
        or status.get("voice_selection") != "试听-02"
        or status.get("distribution_capability_absent") is not True
        or [item.get("content_id") for item in status.get("items", [])]
        != list(EXPECTED_CONTENT_IDS)
    ):
        raise FiveTopicProductionError("已有生产批次状态无效")
    return _expected_result(output_root)


def initialize_production_batch(
    *,
    review_root: Path,
    output_root: Path,
    approval_statement: str,
    reviewer: str,
    reviewed_at: str,
) -> dict[str, Any]:
    """将当前用户批准绑定到审核包；相同重试只校验，不重写。"""
    review_root = Path(review_root).absolute()
    output_root = Path(output_root).absolute()
    if approval_statement != APPROVAL_STATEMENT:
        raise FiveTopicProductionError("批准文本没有明确覆盖本批次五条内容")
    if reviewer != APPROVED_REVIEWER:
        raise FiveTopicProductionError("审核者与交接指定身份不一致")
    reviewed_at = _validate_iso_timestamp(reviewed_at)
    _reject_reparse_chain(output_root.parent)
    if output_root.exists():
        _reject_reparse_chain(output_root)
        return _validate_initialized_batch(
            review_root,
            output_root,
            approval_statement=approval_statement,
            reviewer=reviewer,
            reviewed_at=reviewed_at,
        )
    if not output_root.parent.is_dir():
        raise FiveTopicProductionError("生产输出父目录不存在")

    _, handoff = _validate_review_pack(review_root)
    approval_items = _approval_items(review_root, handoff)
    approval = {
        "schema": "benchmark-five-topic-medical-approval-v1",
        "batch_id": "HB20260829",
        "status": "approved_for_draft_production",
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "approval_statement": approval_statement,
        "approval_statement_sha256": hashlib.sha256(
            approval_statement.encode("utf-8")
        ).hexdigest(),
        "attestation_method": "explicit_current_user_message",
        "cryptographic_signature_present": False,
        "review_handoff_sha256": sha256_file(
            review_root / "medical-review-handoff-v1.json"
        ),
        "review_artifact_receipts_sha256": sha256_file(
            review_root / "artifact-receipts-v1.json"
        ),
        "scope": APPROVAL_SCOPE,
        "items": approval_items,
        "distribution_capability_absent": True,
    }
    status = {
        "schema": "benchmark-five-topic-production-status-v1",
        "batch_id": "HB20260829",
        "medical_approval": "approved",
        "voice_selection": "试听-02",
        "items": [
            {
                "content_id": content_id,
                "state": "approved_for_draft_production",
                "next_action": "generate_local_voice",
            }
            for content_id in EXPECTED_CONTENT_IDS
        ],
        "distribution_capability_absent": True,
    }
    staging = output_root.parent / f".{output_root.name}.staging-{uuid4().hex}"
    try:
        staging.mkdir(mode=0o700)
        (staging / "topics").mkdir()
        _write_json(staging / "medical-approval-v1.json", approval)
        status["medical_approval_receipt_sha256"] = sha256_file(
            staging / "medical-approval-v1.json"
        )
        _write_json(staging / "batch-status-v1.json", status)
        _validate_initialized_batch(
            review_root,
            staging,
            approval_statement=approval_statement,
            reviewer=reviewer,
            reviewed_at=reviewed_at,
        )
        if output_root.exists():
            raise FiveTopicProductionError("生产输出在提交前已出现")
        os.replace(staging, output_root)
    except Exception:
        if (
            staging.exists()
            and staging.parent == output_root.parent
            and staging.name.startswith(f".{output_root.name}.staging-")
        ):
            shutil.rmtree(staging)
        raise
    return _expected_result(output_root)


def validate_production_batch(
    *, review_root: Path, output_root: Path
) -> dict[str, Any]:
    """从磁盘重验批准及其五条稿件绑定。"""
    review_root = Path(review_root).absolute()
    output_root = Path(output_root).absolute()
    approval = _load_json(output_root / "medical-approval-v1.json", "医学批准记录")
    return _validate_initialized_batch(
        review_root,
        output_root,
        approval_statement=approval.get("approval_statement"),
        reviewer=approval.get("reviewer"),
        reviewed_at=approval.get("reviewed_at"),
    )


def approved_topic_inputs(
    *, review_root: Path, output_root: Path, content_id: str
) -> dict[str, Any]:
    """只返回当前批准精确绑定的一条稿件与分镜输入。"""
    validate_production_batch(review_root=review_root, output_root=output_root)
    if content_id not in EXPECTED_CONTENT_IDS:
        raise FiveTopicProductionError("内容编号不属于当前批准批次")
    approval = _load_json(output_root / "medical-approval-v1.json", "医学批准记录")
    matches = [item for item in approval["items"] if item.get("content_id") == content_id]
    if len(matches) != 1:
        raise FiveTopicProductionError("医学批准记录没有唯一绑定当前内容")
    topic_root = review_root / "topics" / content_id
    script_path = topic_root / "narration-script-v01.txt"
    outline_path = topic_root / "storyboard-outline-v01.json"
    script = script_path.read_text(encoding="utf-8").strip()
    outline = _load_json(outline_path, "分镜提纲")
    if (
        sha256_file(script_path) != matches[0]["script_sha256"]
        or sha256_file(outline_path) != matches[0]["storyboard_sha256"]
    ):
        raise FiveTopicProductionError("批准后的稿件或分镜哈希已变更")
    return {
        "content_id": content_id,
        "topic": matches[0]["topic"],
        "script": script,
        "script_sha256": matches[0]["script_sha256"],
        "outline": outline,
        "storyboard_sha256": matches[0]["storyboard_sha256"],
        "approval_receipt_sha256": sha256_file(output_root / "medical-approval-v1.json"),
    }


def normalize_spoken_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(
        character.lower()
        for character in normalized
        if not unicodedata.category(character).startswith(("P", "Z"))
    )


def assess_asr_completeness(expected: str, recognized: str) -> dict[str, Any]:
    """用宽容少量识别错字的离线ASR分数，辅助发现明显漏读或增读。"""
    expected_normalized = normalize_spoken_text(expected)
    recognized_normalized = normalize_spoken_text(recognized)
    if not expected_normalized or not recognized_normalized:
        raise FiveTopicProductionError("ASR完整性文本不能为空")
    length_ratio = len(recognized_normalized) / len(expected_normalized)
    similarity = SequenceMatcher(
        None, expected_normalized, recognized_normalized, autojunk=False
    ).ratio()
    thresholds = {
        "minimum_length_ratio": 0.9,
        "maximum_length_ratio": 1.1,
        "minimum_sequence_similarity": 0.9,
    }
    passed = (
        thresholds["minimum_length_ratio"]
        <= length_ratio
        <= thresholds["maximum_length_ratio"]
        and similarity >= thresholds["minimum_sequence_similarity"]
    )
    return {
        "status": (
            "auxiliary_text_completeness_check_passed"
            if passed
            else "auxiliary_text_completeness_check_failed"
        ),
        "normalized_expected_length": len(expected_normalized),
        "normalized_recognized_length": len(recognized_normalized),
        "length_ratio": round(length_ratio, 6),
        "sequence_similarity": round(similarity, 6),
        "thresholds": thresholds,
    }


def assess_caption_timing(
    cues: Sequence[Mapping[str, Any]],
    segments: Sequence[Mapping[str, Any]],
    *,
    duration_seconds: float,
) -> dict[str, Any]:
    """用本地 ASR 分段的字符位置投影，检查草稿字幕边界是否严重偏离语音。"""
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(float(duration_seconds))
        or duration_seconds <= 0
        or not cues
        or not segments
    ):
        raise FiveTopicProductionError("字幕时序检查输入无效")
    cue_weights: list[int] = []
    for cue in cues:
        start = float(cue.get("start_seconds", -1))
        end = float(cue.get("end_seconds", -1))
        weight = len(normalize_spoken_text(str(cue.get("text", ""))))
        if not 0 <= start < end <= float(duration_seconds) or weight <= 0:
            raise FiveTopicProductionError("字幕时序检查的 cue 无效")
        cue_weights.append(weight)
    normalized_segments: list[dict[str, float | int]] = []
    previous_end = 0.0
    for segment in segments:
        start = max(0.0, float(segment.get("start_seconds", -1)))
        end = min(float(duration_seconds), float(segment.get("end_seconds", -1)))
        weight = len(normalize_spoken_text(str(segment.get("text", ""))))
        if start < previous_end - 0.01 or not start < end or weight <= 0:
            raise FiveTopicProductionError("字幕时序检查的 ASR 分段无效")
        normalized_segments.append({"start": start, "end": end, "weight": weight})
        previous_end = end
    total_cue_weight = sum(cue_weights)
    total_segment_weight = sum(int(item["weight"]) for item in normalized_segments)
    segment_offsets = [0]
    for segment in normalized_segments:
        segment_offsets.append(segment_offsets[-1] + int(segment["weight"]))

    def projected_time(fraction: float) -> float:
        target = max(0.0, min(1.0, fraction)) * total_segment_weight
        for index, segment in enumerate(normalized_segments):
            if target <= segment_offsets[index + 1]:
                position = (target - segment_offsets[index]) / int(segment["weight"])
                return float(segment["start"]) + position * (
                    float(segment["end"]) - float(segment["start"])
                )
        return float(normalized_segments[-1]["end"])

    deviations: list[float] = []
    consumed = 0
    for cue, weight in zip(cues, cue_weights, strict=True):
        ideal_start = projected_time(consumed / total_cue_weight)
        consumed += weight
        ideal_end = projected_time(consumed / total_cue_weight)
        deviations.extend(
            (
                abs(float(cue["start_seconds"]) - ideal_start),
                abs(float(cue["end_seconds"]) - ideal_end),
            )
        )
    maximum = max(deviations)
    mean = sum(deviations) / len(deviations)
    limit = 2.0
    return {
        "status": (
            "caption_timing_check_passed"
            if maximum <= limit
            else "caption_timing_check_failed"
        ),
        "method": "local_asr_segment_character_projection",
        "speech_start_seconds": round(float(normalized_segments[0]["start"]), 3),
        "speech_end_seconds": round(float(normalized_segments[-1]["end"]), 3),
        "maximum_boundary_deviation_seconds": round(maximum, 3),
        "mean_boundary_deviation_seconds": round(mean, 3),
        "maximum_allowed_deviation_seconds": limit,
        "human_listening_still_required": True,
    }


def _split_subtitle_lines(script: str, maximum: int = 18) -> list[str]:
    if not isinstance(script, str) or not script.strip():
        raise FiveTopicProductionError("配音稿不能为空")
    compact = re.sub(r"\s+", "", script.strip())
    clauses = [
        item
        for item in re.split(r"(?<=[，。！？；：])", compact)
        if item
    ]
    lines: list[str] = []
    for clause in clauses:
        while len(clause) > maximum:
            split_at = maximum
            for marker in ("、", "，", "；", "："):
                position = clause.rfind(marker, 0, maximum)
                if position >= max(6, maximum // 2):
                    split_at = position + 1
                    break
            lines.append(clause[:split_at])
            clause = clause[split_at:]
        if clause:
            lines.append(clause)
    repaired: list[str] = []
    for line in lines:
        if normalize_spoken_text(line):
            repaired.append(line)
            continue
        if not repaired:
            raise FiveTopicProductionError("字幕不能以独立标点开头")
        if len(repaired[-1]) + len(line) <= maximum:
            repaired[-1] += line
            continue
        moved_character = repaired[-1][-1]
        repaired[-1] = repaired[-1][:-1]
        repaired.append(moved_character + line)
    lines = repaired
    if (
        not lines
        or any(len(line) > maximum for line in lines)
        or any(not normalize_spoken_text(line) for line in lines)
    ):
        raise FiveTopicProductionError("字幕拆分超过单行安全区")
    if normalize_spoken_text("".join(lines)) != normalize_spoken_text(script):
        raise FiveTopicProductionError("字幕没有完整覆盖批准稿")
    return lines


def build_subtitle_cues(script: str, *, duration_seconds: float) -> list[dict[str, Any]]:
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(float(duration_seconds))
        or duration_seconds < 8
    ):
        raise FiveTopicProductionError("配音时长无效")
    lines = _split_subtitle_lines(script)
    weights = []
    for line in lines:
        spoken = len(normalize_spoken_text(line))
        pause = 2.2 if line.endswith(("。", "！", "？")) else 1.2
        weights.append(max(1.0, spoken + pause))
    usable = float(duration_seconds) - 0.3
    total = sum(weights)
    cursor = 0.15
    cues: list[dict[str, Any]] = []
    for index, (line, weight) in enumerate(zip(lines, weights, strict=True), start=1):
        start = cursor
        end = float(duration_seconds) - 0.15 if index == len(lines) else start + usable * weight / total
        cues.append(
            {
                "sequence": index,
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "text": line,
                "timing_method": "approved-script character-weighted draft alignment",
            }
        )
        cursor = end
    if any(
        not 0 <= cue["start_seconds"] < cue["end_seconds"] <= duration_seconds
        for cue in cues
    ):
        raise FiveTopicProductionError("字幕时间轴无效")
    return cues


def build_storyboard(
    *,
    content_id: str,
    outline: Mapping[str, Any],
    duration_seconds: float,
    cues: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if content_id not in EXPECTED_CONTENT_IDS:
        raise FiveTopicProductionError("分镜内容编号不属于当前批次")
    if outline.get("content_id") != content_id:
        raise FiveTopicProductionError("分镜提纲与内容编号不一致")
    cards = outline.get("cards")
    if not isinstance(cards, list) or len(cards) != 7:
        raise FiveTopicProductionError("当前批次每条必须有7张单观点卡")
    if not cues:
        raise FiveTopicProductionError("分镜缺少字幕时间轴")
    phase_duration = float(duration_seconds) / len(cards)
    phases = []
    for index, card in enumerate(cards):
        if not isinstance(card, Mapping):
            raise FiveTopicProductionError("分镜卡片无效")
        phases.append(
            {
                "index": index + 1,
                "role": card.get("role"),
                "headline": card.get("on_screen_text"),
                "visual_interaction": card.get("visual_interaction"),
                "start_seconds": round(index * phase_duration, 3),
                "end_seconds": (
                    float(duration_seconds)
                    if index == len(cards) - 1
                    else round((index + 1) * phase_duration, 3)
                ),
            }
        )
    return {
        "schema": "benchmark-five-topic-2p5d-production-storyboard-v1",
        "content_id": content_id,
        "canvas": [1080, 1920],
        "work_canvas": [540, 960],
        "fps": 24,
        "duration_seconds": float(duration_seconds),
        "style": "原创2.5D生活数据场景+程序化中文与图表互动",
        "voice_selection": "试听-02",
        "voice_direction": VOICE_DIRECTION,
        "ai_voice_disclosure": "AI配音",
        "subtitle_cues": [dict(cue) for cue in cues],
        "phases": phases,
        "source_media_policy": {
            "target_account_media_used": False,
            "target_account_voice_copied_or_cloned": False,
            "reference_audio_used": False,
            "programmatic_visuals_only": True,
        },
        "distribution_capability_absent": True,
    }


@lru_cache(maxsize=32)
def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(
            os.fspath(FONT_BOLD if bold else FONT_REGULAR), size=size, index=0
        )
    except OSError as exc:
        raise FiveTopicProductionError("中文渲染字体不可用") from exc


def _phase_at(storyboard: Mapping[str, Any], time_seconds: float) -> Mapping[str, Any]:
    phases = storyboard.get("phases")
    if not isinstance(phases, list) or not phases:
        raise FiveTopicProductionError("生产分镜缺少阶段")
    for phase in phases:
        if float(phase["start_seconds"]) <= time_seconds < float(phase["end_seconds"]):
            return phase
    return phases[-1]


def _active_cue(storyboard: Mapping[str, Any], time_seconds: float) -> Mapping[str, Any] | None:
    cues = storyboard.get("subtitle_cues")
    if not isinstance(cues, list):
        raise FiveTopicProductionError("生产分镜缺少字幕")
    return next(
        (
            cue
            for cue in cues
            if float(cue["start_seconds"]) <= time_seconds < float(cue["end_seconds"])
        ),
        None,
    )


def _ease(value: float) -> float:
    clipped = max(0.0, min(1.0, value))
    return 1 - (1 - clipped) ** 3


def _phase_progress(phase: Mapping[str, Any], time_seconds: float) -> float:
    start = float(phase["start_seconds"])
    end = float(phase["end_seconds"])
    return _ease((time_seconds - start) / max(0.001, min(0.8, end - start)))


def _rounded(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    *,
    fill: str | tuple[int, int, int, int],
    radius: int = 22,
    outline: str | tuple[int, int, int, int] | None = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _wrap_chinese(text: str, maximum_chars: int) -> list[str]:
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return [""]
    return [compact[index : index + maximum_chars] for index in range(0, len(compact), maximum_chars)]


def _draw_background(image: Image.Image, time_seconds: float, content_index: int) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    width, height = image.size
    palettes = (
        ("#EDE2CC", "#B6D4C2", "#F0A26F"),
        ("#E7E1D1", "#9FC7BE", "#E8BC67"),
        ("#F2E6D0", "#B4D6C0", "#EB8B62"),
        ("#E8E0CE", "#9ECBB6", "#EFC77A"),
        ("#EEE4D6", "#A6CFC8", "#E98C63"),
    )
    cream, green, coral = palettes[content_index]
    draw.rectangle((0, 0, width, height), fill=cream)
    drift = math.sin(time_seconds * 0.22) * 12
    draw.ellipse((-120 + drift, 80, 260 + drift, 460), fill=green + "99")
    draw.ellipse((330 - drift, 360, 700 - drift, 760), fill=coral + "66")
    draw.rounded_rectangle((28, 215, 512, 740), radius=34, fill=(255, 255, 255, 74))
    for index in range(7):
        y = 242 + index * 66
        draw.line((54, y, 486, y), fill=(11, 64, 66, 22), width=1)
    draw.ellipse((390 + drift * 0.5, 105, 470 + drift * 0.5, 185), fill=(255, 255, 255, 72))
    draw.ellipse((68 - drift * 0.35, 650, 190 - drift * 0.35, 772), fill=(255, 255, 255, 60))


def _draw_header(
    image: Image.Image,
    phase: Mapping[str, Any],
    progress: float,
) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    offset = round((1 - progress) * 16)
    _rounded(draw, (22, 34 + offset, 518, 196 + offset), fill=(255, 250, 240, 238), radius=28)
    role = str(phase.get("role", "要点"))
    _rounded(draw, (42, 52 + offset, 124, 82 + offset), fill="#0F4B4C", radius=15)
    draw.text((83, 67 + offset), role, font=_font(13, bold=True), fill="#FFF9EE", anchor="mm")
    headline = str(phase.get("headline", ""))
    lines = _wrap_chinese(headline, 14)
    font = _font(26 if len(lines) == 1 else 23, bold=True)
    draw.multiline_text(
        (42, 104 + offset),
        "\n".join(lines[:2]),
        font=font,
        fill="#113E3F",
        spacing=7,
        anchor="lm",
    )
    bar_width = round(438 * progress)
    draw.rounded_rectangle((42, 176 + offset, 42 + bar_width, 183 + offset), radius=4, fill="#E97048")


def _draw_scale_scene(draw: ImageDraw.ImageDraw, phase_index: int, progress: float) -> None:
    if phase_index <= 2:
        _rounded(draw, (126, 300, 414, 548), fill=(13, 70, 72, 232), radius=34)
        draw.text((270, 338), "体重记录", font=_font(18, bold=True), fill="#F5D497", anchor="mm")
        value = 60.0 + progress * (1.6 if phase_index == 1 else 0.8)
        draw.text((270, 420), f"{value:.1f}", font=_font(62, bold=True), fill="#FFF8EA", anchor="mm")
        draw.text((270, 475), "kg", font=_font(18), fill="#B8D8C8", anchor="mm")
        draw.arc((184, 282, 356, 454), 200, 340, fill="#F07A4C", width=8)
    elif phase_index in (3, 4):
        labels = ("饮水", "盐分", "进食", "排便")
        colors = ("#74B6B2", "#F2C66D", "#EA815C", "#8FBF8A")
        for index, (label, color) in enumerate(zip(labels, colors, strict=True)):
            x = 66 + (index % 2) * 224
            y = 284 + (index // 2) * 150
            lift = round((1 - progress) * 18 * (index + 1) / 4)
            _rounded(draw, (x, y + lift, x + 184, y + 116 + lift), fill=(15, 73, 74, 226), radius=24)
            draw.ellipse((x + 20, y + 21 + lift, x + 58, y + 59 + lift), fill=color)
            draw.text((x + 76, y + 40 + lift), label, font=_font(19, bold=True), fill="#FFF8EA", anchor="lm")
            draw.rounded_rectangle((x + 20, y + 82 + lift, x + 20 + round(140 * progress), y + 94 + lift), radius=6, fill=color)
    else:
        _draw_trend_chart(draw, progress, label="连续趋势", color="#E97048")


def _draw_trend_chart(draw: ImageDraw.ImageDraw, progress: float, *, label: str, color: str) -> None:
    _rounded(draw, (52, 276, 488, 620), fill=(13, 66, 68, 232), radius=30)
    draw.text((78, 310), label, font=_font(20, bold=True), fill="#FFF8EA")
    draw.text((462, 315), "示意记录", font=_font(13), fill="#B8D8C8", anchor="rm")
    x0, y0, width, height = 82, 555, 350, 170
    draw.line((x0, y0 - height, x0, y0), fill=(220, 235, 225, 120), width=2)
    draw.line((x0, y0, x0 + width, y0), fill=(220, 235, 225, 120), width=2)
    values = (0.55, 0.62, 0.58, 0.7, 0.65, 0.74, 0.71)
    points = [(x0 + index * width / 6, y0 - value * height) for index, value in enumerate(values)]
    visible = max(2, min(len(points), math.ceil(len(points) * progress)))
    draw.line(points[:visible], fill=color, width=6, joint="curve")
    for x, y in points[:visible]:
        draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill="#F7D78B")


def _draw_measure_scene(draw: ImageDraw.ImageDraw, phase_index: int, progress: float) -> None:
    if phase_index <= 2:
        cards = (("体重", "60.0 kg", "#E97048"), ("腰围", "-2 cm", "#78B9A6"))
        for index, (label, value, color) in enumerate(cards):
            x = 48 + index * 230
            _rounded(draw, (x, 300, x + 206, 500), fill=(14, 68, 70, 232), radius=28)
            draw.text((x + 26, 338), label, font=_font(17, bold=True), fill="#C9E1D3")
            draw.text((x + 103, 414), value, font=_font(31, bold=True), fill=color, anchor="mm")
            draw.rounded_rectangle((x + 28, 458, x + 28 + round(150 * progress), 470), radius=6, fill=color)
    elif phase_index <= 4:
        labels = ("体重", "腰围", "耐力", "习惯")
        for index, label in enumerate(labels):
            angle = math.pi * 2 * index / 4 - math.pi / 2
            x = 270 + math.cos(angle) * 145
            y = 430 + math.sin(angle) * 135
            radius = 42 + round(5 * progress)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(15, 73, 74, 235))
            draw.text((x, y), label, font=_font(17, bold=True), fill="#FFF8EA", anchor="mm")
        draw.ellipse((225, 385, 315, 475), fill="#E97048")
        draw.text((270, 430), "综合看", font=_font(18, bold=True), fill="#FFFFFF", anchor="mm")
    else:
        _draw_trend_chart(draw, progress, label="四项连续记录", color="#78B9A6")


def _draw_takeout_scene(draw: ImageDraw.ImageDraw, phase_index: int, progress: float) -> None:
    _rounded(draw, (66, 270, 474, 646), fill=(15, 72, 73, 232), radius=34)
    draw.text((270, 308), "今天的外卖餐盒", font=_font(20, bold=True), fill="#FFF8EA", anchor="mm")
    plate = (135, 342, 405, 612)
    draw.ellipse(plate, fill="#F8EFD9", outline="#D4B979", width=5)
    if phase_index == 1:
        draw.text((270, 475), "先看食物类别", font=_font(24, bold=True), fill="#134849", anchor="mm")
    else:
        vegetable_share = min(0.5, 0.12 + progress * 0.38) if phase_index >= 2 else 0.12
        draw.pieslice(plate, 90, 90 + 360 * vegetable_share, fill="#76B68E")
        if phase_index >= 3:
            draw.pieslice(plate, 90 + 360 * vegetable_share, 280, fill="#E98A61")
        if phase_index >= 4:
            draw.pieslice(plate, 280, 450, fill="#F0C670")
        legend = (("蔬菜", "#76B68E"), ("鱼蛋豆瘦肉", "#E98A61"), ("适量主食", "#F0C670"))
        for index, (label, color) in enumerate(legend):
            draw.ellipse((92, 655 + index * 34, 110, 673 + index * 34), fill=color)
            draw.text((124, 664 + index * 34), label, font=_font(15), fill="#153F40", anchor="lm")


def _draw_protein_scene(draw: ImageDraw.ImageDraw, phase_index: int, progress: float) -> None:
    labels = ("鱼", "蛋", "奶", "豆", "坚果", "瘦肉")
    colors = ("#70B8B3", "#F2C66D", "#F4E2B8", "#7AB28A", "#D6A765", "#E98561")
    if phase_index <= 3:
        for index, (label, color) in enumerate(zip(labels, colors, strict=True)):
            angle = math.pi * 2 * index / 6 - math.pi / 2 + time_offset(progress)
            x = 270 + math.cos(angle) * 152
            y = 448 + math.sin(angle) * 155
            radius = 38
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
            draw.text((x, y), label, font=_font(17, bold=True), fill="#143F40", anchor="mm")
        draw.ellipse((212, 390, 328, 506), fill="#124F50")
        draw.text((270, 448), "多样轮换", font=_font(19, bold=True), fill="#FFF8EA", anchor="mm")
    elif phase_index <= 5:
        _rounded(draw, (80, 292, 460, 626), fill=(15, 72, 73, 232), radius=30)
        draw.text((270, 332), "均衡餐盘", font=_font(20, bold=True), fill="#FFF8EA", anchor="mm")
        plate = (150, 365, 390, 605)
        draw.ellipse(plate, fill="#F8EFD9", outline="#D3B878", width=4)
        draw.pieslice(plate, 90, 270, fill="#7EB48C")
        draw.pieslice(plate, 270, 360, fill="#EA8961")
        draw.pieslice(plate, 360, 450, fill="#F0C66F")
    else:
        _draw_trend_chart(draw, progress, label="需要量因人而异", color="#F0C66F")


def time_offset(progress: float) -> float:
    return (progress - 0.5) * 0.12


def _draw_check_scene(draw: ImageDraw.ImageDraw, phase_index: int, progress: float) -> None:
    labels = ("称重时间", "盐分与进食", "睡眠与活动", "连续记录")
    if phase_index == 1:
        _rounded(draw, (92, 318, 448, 550), fill=(15, 72, 73, 232), radius=32)
        draw.text((270, 380), "平台期？", font=_font(42, bold=True), fill="#F1C771", anchor="mm")
        draw.text((270, 468), "先排查，再判断", font=_font(22, bold=True), fill="#FFF8EA", anchor="mm")
    elif phase_index <= 5:
        for index, label in enumerate(labels):
            y = 286 + index * 92
            active = index < phase_index - 1 or (index == phase_index - 2 and progress > 0.3)
            _rounded(draw, (72, y, 468, y + 66), fill=(15, 72, 73, 224), radius=20)
            draw.ellipse((92, y + 17, 124, y + 49), fill="#77B69A" if active else "#456D69")
            if active:
                draw.line((101, y + 33, 108, y + 40, 118, y + 25), fill="#FFFFFF", width=4)
            draw.text((144, y + 33), label, font=_font(18, bold=True), fill="#FFF8EA", anchor="lm")
    else:
        _draw_trend_chart(draw, progress, label="校准后的多周趋势", color="#77B69A")


def _draw_center_visual(
    image: Image.Image,
    *,
    content_id: str,
    phase_index: int,
    progress: float,
) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    if content_id.endswith("001"):
        _draw_scale_scene(draw, phase_index, progress)
    elif content_id.endswith("002"):
        _draw_measure_scene(draw, phase_index, progress)
    elif content_id.endswith("003"):
        _draw_takeout_scene(draw, phase_index, progress)
    elif content_id.endswith("004"):
        _draw_protein_scene(draw, phase_index, progress)
    else:
        _draw_check_scene(draw, phase_index, progress)


def _draw_subtitle_and_footer(
    image: Image.Image,
    storyboard: Mapping[str, Any],
    time_seconds: float,
) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    cue = _active_cue(storyboard, time_seconds)
    if cue is not None:
        _rounded(draw, (24, 790, 516, 876), fill=(8, 44, 46, 236), radius=22)
        text = str(cue["text"])
        font = _font(22, bold=True)
        if draw.textbbox((0, 0), text, font=font)[2] > 450:
            raise FiveTopicProductionError("烧录字幕超过安全宽度")
        draw.text((270, 833), text, font=font, fill="#FFFFFF", anchor="mm")
    draw.text(
        (270, 918),
        "日常观察 · 非诊断 · AI配音",
        font=_font(13),
        fill=(21, 65, 65, 230),
        anchor="mm",
    )


def render_programmatic_frame(
    storyboard: Mapping[str, Any], *, time_seconds: float
) -> Image.Image:
    """生成一帧原创程序化2.5D画面，不读取对标素材。"""
    content_id = storyboard.get("content_id")
    duration = storyboard.get("duration_seconds")
    if (
        content_id not in EXPECTED_CONTENT_IDS
        or isinstance(time_seconds, bool)
        or not isinstance(time_seconds, (int, float))
        or not math.isfinite(float(time_seconds))
        or not isinstance(duration, (int, float))
        or not 0 <= time_seconds <= float(duration)
    ):
        raise FiveTopicProductionError("2.5D画面请求无效")
    image = Image.new("RGB", WORK_CANVAS, "#EEE3D1")
    content_index = EXPECTED_CONTENT_IDS.index(content_id)
    _draw_background(image, float(time_seconds), content_index)
    phase = _phase_at(storyboard, float(time_seconds))
    progress = _phase_progress(phase, float(time_seconds))
    _draw_header(image, phase, progress)
    _draw_center_visual(
        image,
        content_id=content_id,
        phase_index=int(phase["index"]),
        progress=progress,
    )
    _draw_subtitle_and_footer(image, storyboard, float(time_seconds))
    return image
