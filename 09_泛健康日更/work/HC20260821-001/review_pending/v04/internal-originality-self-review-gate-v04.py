#!/usr/bin/env python3
"""Fail-closed internal originality self-review gate for HC20260821-001 v04."""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


WORK_DIR = Path(__file__).resolve().parent
CANONICAL_RELATIVE = Path(
    "integrations/health_trend_intelligence/src/health_trend_intelligence/canonical.py"
)
EXPECTED_V04_RELATIVE = (
    Path("09_\u6cdb\u5065\u5eb7\u65e5\u66f4")
    / "work"
    / "HC20260821-001"
    / "review_pending"
    / "v04"
)


def _find_repository_context() -> tuple[Path, Path]:
    for parent in (WORK_DIR, *WORK_DIR.parents):
        candidate = parent / CANONICAL_RELATIVE
        if candidate.is_file():
            return parent.resolve(), candidate.parent.parent.resolve()
    raise RuntimeError("canonical_module_not_found")


try:
    REPO_ROOT, CANONICAL_SOURCE_ROOT = _find_repository_context()
    sys.path.insert(0, str(CANONICAL_SOURCE_ROOT))
    from health_trend_intelligence.canonical import (  # type: ignore[import-not-found]
        canonical_json_bytes,
        load_unique_json,
        sha256_bytes,
    )
except (ImportError, RuntimeError) as error:
    print(f"ERROR canonical_module_unavailable: {error}", file=sys.stderr)
    raise SystemExit(2)


MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_REGISTRY_BYTES = 1024 * 1024
CONTENT_ID = "HC20260821-001"
VERSION = "v04"
NAMESPACE = "moneyprinter-internal-originality-self-review-v1"
FORBIDDEN_NAMESPACE = "moneyprinter-paid-generation-v1"
SELF_REVIEWER_IDENTITY = "hu-qiusheng"
EXPECTED_SIGNER_FINGERPRINT = "SHA256:FfNeceoe/rlIHNwiOjo/7oE6r2VnpS7O3O2fUoImmJI"
EXPECTED_LIVE_REGISTRY_SHA256 = "98c653a4c5e44bd831741bbbf354a4a7f2bd773c4267cacaca0f7e1a454af4f5"
REQUEST_NAME = "internal-originality-self-review-request-v04.json"
REGISTRY_NAME = "internal-originality-self-review-allowed-signers"
RESPONSE_NAME = "internal-originality-self-review-response-v04.json"
SIGNATURE_NAME = f"{RESPONSE_NAME}.sig"
RECEIPT_NAME = "internal-originality-self-review-verification-receipt-v04.json"
SNAPSHOT_ROOT_NAME = "internal-self-review-verified-snapshots"
SNAPSHOT_MANIFEST_NAME = "internal-originality-self-review-snapshot-manifest-v04.json"
REQUEST_BYTES = 1465
REQUEST_SHA256 = "22c1037f1b9fc5e751be6736aead40a4b9c5a5649b2c48023861859ceeb16426"
ARTIFACTS = {
    "narration-v04-self-review.txt": (
        861,
        "0607af00bf01a875ae9fa53b8564572fbd78fa46b6608ce9e239be6b5874849e",
    ),
    "storyboard-v04-self-review.md": (
        3689,
        "659ca99fabbaeb2903ba5f8dce507cb67b2b3e1214f329363e9565dc90a7a4b7",
    ),
    "internal-originality-self-review-handoff-v04.md": (
        4270,
        "f1b34bdae5b24e43b452e90253401964e1f9a3e9732c5b41ad4c1144d9d791a3",
    ),
}
RESPONSE_FIELDS = {
    "conflict_of_interest_disclosed", "content_id", "decision", "handoff_sha256",
    "independence_waived", "independent_from_production", "limitations",
    "local_voice_target_acknowledged", "narration_sha256", "notes",
    "policy_change_acknowledged", "request_sha256", "review_id", "review_mode",
    "reviewed_all_frozen_artifacts", "reviewed_at", "reviewer_identity",
    "reviewer_name", "reviewer_role", "schema", "scope", "signature_algorithm",
    "signature_file", "signing_key_fingerprint", "signing_namespace",
    "storyboard_sha256", "version",
}
RECEIPT_FIELDS = {
    "allowed_signers_sha256", "content_id", "decision", "handoff_sha256",
    "local_voice_input_policy", "local_voice_input_root", "local_voice_target",
    "local_voice_test_unlocked", "narration_sha256", "production_unlocked",
    "request_sha256", "requires_consumer_revalidation", "response_sha256", "review_id",
    "reviewer_identity", "schema", "signature_sha256", "signing_key_fingerprint",
    "signing_namespace", "snapshot_manifest_sha256", "snapshot_path",
    "snapshot_release_sha256",
    "storyboard_sha256", "verified_at", "version",
}
RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
OPENSSH_TIME_RE = re.compile(r"^\d{8}(?:\d{4}(?:\d{2})?)?Z$")


class GateError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Signer:
    identity: str
    fingerprint: str
    key_type: str
    key_data: str
    valid_after: str | None
    valid_before: str | None
    minimal_registry_payload: bytes


@dataclass(frozen=True)
class Bindings:
    request: dict[str, Any]
    request_payload: bytes
    artifact_payloads: dict[str, bytes]
    signers: list[Signer]
    registry_payload: bytes


@dataclass(frozen=True)
class SnapshotPlan:
    relative_path: str
    manifest_sha256: str
    release_sha256: str
    files: dict[str, bytes]


@dataclass(frozen=True)
class AuthenticatedLocalVoiceInput:
    narration_bytes: bytes
    envelope_payload: bytes


def fail(code: str, detail: str = "") -> None:
    raise GateError(code, detail)


def validate_controlled_root() -> bool:
    try:
        relative = WORK_DIR.relative_to(REPO_ROOT)
    except ValueError:
        fail("uncontrolled_v04_root", str(WORK_DIR))
    if relative != EXPECTED_V04_RELATIVE:
        fail("uncontrolled_v04_root", str(WORK_DIR))
    temp_root = Path(tempfile.gettempdir()).resolve()
    controlled_test_fixture = REPO_ROOT == temp_root or temp_root in REPO_ROOT.parents
    if controlled_test_fixture:
        fixture_root = REPO_ROOT.parent
        if (
            fixture_root.parent != temp_root
            or not fixture_root.name.startswith("mpt-originality-self-review-gate-v04-")
            or REPO_ROOT.name != "MoneyPrinterTurbo"
        ):
            fail("uncontrolled_v04_root", str(WORK_DIR))
    return controlled_test_fixture


def _normalized_absolute(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def require_fixed_path(raw_path: str, expected: Path, *, kind: str) -> Path:
    candidate = Path(raw_path)
    if _normalized_absolute(candidate) != _normalized_absolute(expected):
        fail(f"{kind}_path_not_allowed", str(candidate))
    if expected.is_symlink():
        fail(f"{kind}_path_not_allowed", "symbolic links are forbidden")
    return expected


def read_limited(path: Path, *, kind: str, limit: int = MAX_FILE_BYTES) -> bytes:
    try:
        with path.open("rb") as stream:
            payload = stream.read(limit + 1)
    except FileNotFoundError:
        fail(f"{kind}_file_not_found", str(path))
    except OSError as error:
        fail(f"{kind}_file_unreadable", str(error))
    if len(payload) > limit:
        fail(f"{kind}_file_too_large", f"limit={limit}")
    return payload


def strict_json(payload: bytes, *, kind: str) -> Any:
    try:
        return load_unique_json(payload)
    except (TypeError, ValueError, UnicodeError) as error:
        fail("invalid_json", f"{kind}: {error}")


def canonical_bytes(value: Any, *, kind: str) -> bytes:
    try:
        return canonical_json_bytes(value)
    except (TypeError, ValueError, UnicodeError) as error:
        fail("canonical_encoding_error", f"{kind}: {error}")


def parse_rfc3339(value: Any, *, code: str) -> datetime:
    if not isinstance(value, str) or not RFC3339_RE.fullmatch(value):
        fail(code, "expected timezone-qualified RFC3339 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        fail(code, "invalid calendar date or time")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        fail(code, "timezone is required")
    return parsed


def _read_ssh_string(blob: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(blob):
        fail("invalid_allowed_signers", "truncated SSH key blob")
    length = struct.unpack(">I", blob[offset : offset + 4])[0]
    start = offset + 4
    end = start + length
    if end > len(blob):
        fail("invalid_allowed_signers", "truncated SSH key field")
    return blob[start:end], end


def key_fingerprint(key_type: str, encoded_key: str) -> str:
    if key_type != "ssh-ed25519":
        fail("invalid_allowed_signers", "only ssh-ed25519 keys are qualified")
    try:
        blob = base64.b64decode(encoded_key, validate=True)
    except (ValueError, binascii.Error):
        fail("invalid_allowed_signers", "invalid public-key base64")
    algorithm, offset = _read_ssh_string(blob, 0)
    public_key, offset = _read_ssh_string(blob, offset)
    if algorithm != b"ssh-ed25519" or len(public_key) != 32 or offset != len(blob):
        fail("invalid_allowed_signers", "invalid Ed25519 OpenSSH key blob")
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{digest}"


def validate_signer_trust(
    identity: str,
    fingerprint: str,
    *,
    allow_temporary_key: bool = False,
) -> None:
    if identity != SELF_REVIEWER_IDENTITY:
        fail("self_reviewer_identity_required")
    if not isinstance(fingerprint, str) or not fingerprint.startswith("SHA256:"):
        fail("invalid_signing_key_fingerprint")
    if not allow_temporary_key and fingerprint != EXPECTED_SIGNER_FINGERPRINT:
        fail("untrusted_signing_key_fingerprint")


def _split_quoted(value: str, *, separator: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False
    for character in value:
        if escaped:
            current.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
            current.append(character)
        elif character == '"':
            quoted = not quoted
            current.append(character)
        elif character == separator and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(character)
    if escaped or quoted:
        fail("invalid_allowed_signers", "unterminated quote or escape")
    parts.append("".join(current))
    return parts


def _split_allowed_signer_fields(line: str) -> list[str]:
    fields: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False
    for character in line.strip():
        if escaped:
            current.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
            current.append(character)
        elif character == '"':
            quoted = not quoted
            current.append(character)
        elif character.isspace() and not quoted:
            if current:
                fields.append("".join(current))
                current = []
        else:
            current.append(character)
    if escaped or quoted:
        fail("invalid_allowed_signers", "unterminated quote or escape")
    if current:
        fields.append("".join(current))
    return fields


def _unquote_option_value(raw_value: str, *, name: str) -> str:
    if len(raw_value) < 2 or not raw_value.startswith('"') or not raw_value.endswith('"'):
        fail("invalid_allowed_signers", f"{name} must use double quotes")
    value = raw_value[1:-1]
    if not value or "\\" in value or '"' in value:
        fail("invalid_allowed_signers", f"unsupported {name} value")
    return value


def _parse_supported_options(token: str) -> dict[str, str]:
    options: dict[str, str] = {}
    for item in _split_quoted(token, separator=","):
        if "=" not in item:
            fail("invalid_allowed_signers", f"unsupported option: {item}")
        name, raw_value = item.split("=", 1)
        if name not in {"namespaces", "valid-after", "valid-before"} or name in options:
            fail("invalid_allowed_signers", f"unsupported or duplicate option: {name}")
        value = _unquote_option_value(raw_value, name=name)
        if name in {"valid-after", "valid-before"} and not OPENSSH_TIME_RE.fullmatch(value):
            fail("invalid_allowed_signers", f"unsupported {name} timestamp")
        options[name] = value
    return options


def _openssh_line_matches(raw_line: str, identity: str) -> bool:
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        fail("ssh_keygen_not_found")
    try:
        with tempfile.TemporaryDirectory(prefix="mpt-originality-registry-") as temporary_directory:
            registry = Path(temporary_directory) / "allowed_signers"
            registry.write_text(raw_line.rstrip("\r\n") + "\n", encoding="utf-8", newline="\n")
            match = subprocess.run(
                [ssh_keygen, "-Y", "match-principals", "-I", identity, "-f", str(registry)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
    except (OSError, subprocess.SubprocessError) as error:
        fail("invalid_allowed_signers", str(error))
    return match.returncode == 0


def _minimal_registry_payload(
    identity: str,
    key_type: str,
    key_data: str,
    options: dict[str, str],
) -> bytes:
    constrained_options = [f'namespaces="{NAMESPACE}"']
    for name in ("valid-after", "valid-before"):
        if name in options:
            constrained_options.append(f'{name}="{options[name]}"')
    line = f"{identity} {','.join(constrained_options)} {key_type} {key_data}\n"
    return line.encode("ascii")


def load_signers(registry_payload: bytes | None = None) -> tuple[list[Signer], bytes]:
    allow_temporary_key = validate_controlled_root()
    if registry_payload is None:
        path = WORK_DIR / REGISTRY_NAME
        registry_payload = read_limited(path, kind="allowed_signers", limit=MAX_REGISTRY_BYTES)
    elif len(registry_payload) > MAX_REGISTRY_BYTES:
        fail("allowed_signers_file_too_large", f"limit={MAX_REGISTRY_BYTES}")
    if (
        not allow_temporary_key
        and sha256_bytes(registry_payload) != EXPECTED_LIVE_REGISTRY_SHA256
    ):
        fail("live_registry_binding_mismatch")
    try:
        text = registry_payload.decode("utf-8")
    except UnicodeError as error:
        fail("invalid_allowed_signers", str(error))
    signers_by_binding: dict[tuple[str, str], Signer] = {}
    registration_semantics: dict[
        tuple[str, str],
        tuple[str, str, str | None, str | None, str | None],
    ] = {}
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = _split_allowed_signer_fields(line)
        if len(fields) < 3:
            fail("invalid_allowed_signers", f"line {line_number}: malformed entry")
        if fields[1].startswith("ssh-"):
            key_index = 1
        elif len(fields) >= 4 and fields[2].startswith("ssh-"):
            key_index = 2
        else:
            fail("invalid_allowed_signers", f"line {line_number}: malformed key fields")
        if key_index + 1 >= len(fields):
            fail("invalid_allowed_signers", f"line {line_number}: unsupported field layout")
        identities = fields[0].split(",")
        if not identities or any(not identity for identity in identities):
            fail("invalid_allowed_signers", f"line {line_number}: missing identity")
        if identities != [SELF_REVIEWER_IDENTITY]:
            fail("self_reviewer_identity_required", f"line {line_number}")
        options = _parse_supported_options(fields[1]) if key_index == 2 else {}
        namespace_value = options.get("namespaces")
        namespaces = namespace_value.split(",") if namespace_value is not None else []
        if FORBIDDEN_NAMESPACE in namespaces:
            fail("forbidden_production_signing_namespace", f"line {line_number}")
        if fields[key_index] != "ssh-ed25519":
            continue
        fingerprint = key_fingerprint(fields[key_index], fields[key_index + 1])
        for identity in identities:
            validate_signer_trust(
                identity,
                fingerprint,
                allow_temporary_key=allow_temporary_key,
            )
            binding_key = (identity, fingerprint)
            semantics = (
                fields[key_index],
                fields[key_index + 1],
                namespace_value,
                options.get("valid-after"),
                options.get("valid-before"),
            )
            previous_semantics = registration_semantics.get(binding_key)
            if previous_semantics is not None and previous_semantics != semantics:
                fail(
                    "ambiguous_signer_registration",
                    f"identity={identity}; fingerprint={fingerprint}",
                )
            registration_semantics[binding_key] = semantics
            if key_index != 2 or namespaces != [NAMESPACE]:
                continue
            if _openssh_line_matches(raw_line, identity):
                candidate = Signer(
                    identity=identity,
                    fingerprint=fingerprint,
                    key_type=fields[key_index],
                    key_data=fields[key_index + 1],
                    valid_after=options.get("valid-after"),
                    valid_before=options.get("valid-before"),
                    minimal_registry_payload=_minimal_registry_payload(
                        identity,
                        fields[key_index],
                        fields[key_index + 1],
                        options,
                    ),
                )
                existing = signers_by_binding.get(binding_key)
                if existing is not None:
                    if (
                        existing.key_type != candidate.key_type
                        or existing.key_data != candidate.key_data
                        or existing.valid_after != candidate.valid_after
                        or existing.valid_before != candidate.valid_before
                    ):
                        fail(
                            "ambiguous_signer_registration",
                            f"identity={identity}; fingerprint={fingerprint}",
                        )
                    continue
                signers_by_binding[binding_key] = candidate
    signers = list(signers_by_binding.values())
    if not signers:
        fail("missing_self_reviewer_key", "no qualified hu-qiusheng Ed25519 signer")
    return signers, registry_payload


def select_response_signer(response: dict[str, Any], signers: list[Signer]) -> Signer:
    matches = [
        signer
        for signer in signers
        if signer.identity == response["reviewer_identity"]
        and signer.fingerprint == response["signing_key_fingerprint"]
    ]
    if not matches:
        if any(signer.identity == response["reviewer_identity"] for signer in signers):
            fail("signing_key_fingerprint_mismatch")
        fail("reviewer_not_registered")
    if len(matches) != 1:
        fail("ambiguous_signer_registration", response["reviewer_identity"])
    return matches[0]


def verify_detached_signature(
    response: dict[str, Any],
    response_payload: bytes,
    signature_payload: bytes,
    signer: Signer,
) -> None:
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        fail("ssh_keygen_not_found")
    try:
        with tempfile.TemporaryDirectory(
            prefix="mpt-originality-self-review-verify-"
        ) as temporary_directory:
            verification_dir = Path(temporary_directory)
            verified_registry = verification_dir / "allowed_signers"
            verified_signature = verification_dir / "response.sig"
            verified_registry.write_bytes(signer.minimal_registry_payload)
            verified_signature.write_bytes(signature_payload)
            verification = subprocess.run(
                [
                    ssh_keygen,
                    "-Y",
                    "verify",
                    "-f",
                    str(verified_registry),
                    "-I",
                    response["reviewer_identity"],
                    "-n",
                    NAMESPACE,
                    "-s",
                    str(verified_signature),
                ],
                input=response_payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
    except (OSError, subprocess.SubprocessError) as error:
        fail("signature_verification_failed", str(error))
    if verification.returncode != 0:
        fail("signature_verification_failed", f"ssh-keygen exit={verification.returncode}")


def validate_bindings() -> Bindings:
    validate_controlled_root()
    request_path = WORK_DIR / REQUEST_NAME
    request_payload = read_limited(request_path, kind="request")
    if len(request_payload) != REQUEST_BYTES or sha256_bytes(request_payload) != REQUEST_SHA256:
        fail("request_binding_mismatch", str(request_path))
    request = strict_json(request_payload, kind="request")
    if not isinstance(request, dict) or canonical_bytes(request, kind="request") != request_payload:
        fail("request_not_canonical_json")
    artifact_payloads: dict[str, bytes] = {}
    for name, (expected_bytes, expected_sha256) in ARTIFACTS.items():
        payload = read_limited(WORK_DIR / name, kind="artifact")
        if len(payload) != expected_bytes or sha256_bytes(payload) != expected_sha256:
            fail("frozen_artifact_binding_mismatch", name)
        artifact_payloads[name] = payload
    signers, registry_payload = load_signers()
    return Bindings(request, request_payload, artifact_payloads, signers, registry_payload)


def _reject_placeholders(value: Any) -> None:
    if isinstance(value, str) and "REPLACE_WITH" in value:
        fail("placeholder_value", value)
    if isinstance(value, dict):
        for item in value.values():
            _reject_placeholders(item)
    elif isinstance(value, list):
        for item in value:
            _reject_placeholders(item)


def validate_response(
    response: Any,
    *,
    request: dict[str, Any],
    signers: list[Signer],
    now: datetime,
) -> dict[str, Any]:
    if not isinstance(response, dict):
        fail("invalid_response_type", "top level must be an object")
    if set(response) != RESPONSE_FIELDS:
        missing = sorted(RESPONSE_FIELDS - set(response))
        extra = sorted(set(response) - RESPONSE_FIELDS)
        fail("invalid_response_fields", f"missing={missing}; extra={extra}")
    _reject_placeholders(response)
    fixed_values = {
        "conflict_of_interest_disclosed": True,
        "schema": "internal-originality-self-review-response-v1",
        "content_id": CONTENT_ID,
        "version": VERSION,
        "scope": "originality",
        "review_mode": "internal_self_review",
        "independent_from_production": False,
        "independence_waived": True,
        "reviewer_identity": SELF_REVIEWER_IDENTITY,
        "reviewer_name": "胡秋生",
        "reviewer_role": "producer_self_reviewer",
        "policy_change_acknowledged": True,
        "local_voice_target_acknowledged": True,
        "limitations": "本记录属于制作方内部自审，不构成独立外审，也不能证明外部原创性。",
        "reviewed_all_frozen_artifacts": True,
        "signature_algorithm": "Ed25519",
        "signature_file": SIGNATURE_NAME,
        "signing_namespace": NAMESPACE,
        "request_sha256": REQUEST_SHA256,
        "narration_sha256": ARTIFACTS["narration-v04-self-review.txt"][1],
        "storyboard_sha256": ARTIFACTS["storyboard-v04-self-review.md"][1],
        "handoff_sha256": ARTIFACTS["internal-originality-self-review-handoff-v04.md"][1],
    }
    for field, expected in fixed_values.items():
        if response[field] != expected or type(response[field]) is not type(expected):
            fail("response_binding_mismatch", field)
    decision = response["decision"]
    if not isinstance(decision, str) or decision not in {"approved", "changes_required", "rejected"}:
        fail("invalid_decision")
    notes = response["notes"]
    if not isinstance(notes, str):
        fail("invalid_notes")
    if not notes.strip():
        fail("notes_required")
    try:
        if not isinstance(response["review_id"], str):
            raise ValueError
        uuid.UUID(response["review_id"])
    except (ValueError, AttributeError):
        fail("invalid_review_id")
    fingerprint = response["signing_key_fingerprint"]
    if not isinstance(fingerprint, str):
        fail("invalid_signing_key_fingerprint")
    validate_signer_trust(
        response["reviewer_identity"],
        fingerprint,
        allow_temporary_key=validate_controlled_root(),
    )
    select_response_signer(response, signers)
    reviewed_at = parse_rfc3339(response["reviewed_at"], code="invalid_reviewed_at")
    issued_at = parse_rfc3339(request.get("issued_at"), code="invalid_request_issued_at")
    if reviewed_at < issued_at:
        fail("reviewed_at_before_request")
    if reviewed_at > now + timedelta(minutes=5):
        fail("reviewed_at_too_far_in_future")
    return response


def _safe_remove_tree(path: Path, parent: Path, prefix: str) -> None:
    resolved = path.resolve()
    if resolved.parent != parent.resolve() or not resolved.name.startswith(prefix):
        fail("unsafe_cleanup_target", str(resolved))
    def make_writable_and_retry(function: Any, item: str, _error: Any) -> None:
        os.chmod(item, 0o700)
        function(item)
    shutil.rmtree(resolved, onerror=make_writable_and_retry)


def write_atomic(path: Path, payload: bytes) -> None:
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temp_path.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except FileExistsError:
        fail("temporary_output_exists", str(temp_path))
    except OSError as error:
        fail("output_write_failed", str(error))
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def recheck_active_inputs(bindings: Bindings, *, response_payload: bytes, signature_payload: bytes) -> None:
    expected_payloads = {
        REQUEST_NAME: bindings.request_payload,
        REGISTRY_NAME: bindings.registry_payload,
        RESPONSE_NAME: response_payload,
        SIGNATURE_NAME: signature_payload,
        **bindings.artifact_payloads,
    }
    for name, expected in expected_payloads.items():
        kind = "allowed_signers" if name == REGISTRY_NAME else "active_input"
        limit = MAX_REGISTRY_BYTES if name == REGISTRY_NAME else MAX_FILE_BYTES
        if read_limited(WORK_DIR / name, kind=kind, limit=limit) != expected:
            fail("active_input_changed_after_verification", name)


def _snapshot_payloads(bindings: Bindings, response_payload: bytes, signature_payload: bytes) -> dict[str, tuple[str, bytes]]:
    payloads = {
        REQUEST_NAME: ("request", bindings.request_payload),
        REGISTRY_NAME: ("allowed_signers", bindings.registry_payload),
        RESPONSE_NAME: ("response", response_payload),
        SIGNATURE_NAME: ("signature", signature_payload),
    }
    for name, payload in bindings.artifact_payloads.items():
        payloads[name] = ("frozen_artifact", payload)
    return payloads


def build_snapshot_plan(
    bindings: Bindings,
    response: dict[str, Any],
    response_payload: bytes,
    signature_payload: bytes,
) -> SnapshotPlan:
    payloads = _snapshot_payloads(bindings, response_payload, signature_payload)
    manifest = {
        "content_id": CONTENT_ID,
        "files": {
            name: {"bytes": len(payload), "role": role, "sha256": sha256_bytes(payload)}
            for name, (role, payload) in payloads.items()
        },
        "schema": "internal-originality-self-review-snapshot-manifest-v1",
        "version": VERSION,
    }
    manifest_payload = canonical_bytes(manifest, kind="snapshot manifest")
    manifest_sha256 = sha256_bytes(manifest_payload)
    release_binding = canonical_bytes(
        {
            "manifest_sha256": manifest_sha256,
            "response_sha256": sha256_bytes(response_payload),
            "review_id_sha256": sha256_bytes(response["review_id"].encode("utf-8")),
            "schema": "internal-originality-self-review-release-binding-v1",
        },
        kind="snapshot release binding",
    )
    release_sha256 = sha256_bytes(release_binding)
    expected_files = {name: payload for name, (_role, payload) in payloads.items()}
    expected_files[SNAPSHOT_MANIFEST_NAME] = manifest_payload
    return SnapshotPlan(
        relative_path=f"{SNAPSHOT_ROOT_NAME}/release-{release_sha256}",
        manifest_sha256=manifest_sha256,
        release_sha256=release_sha256,
        files=expected_files,
    )


def _stat_signature(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        getattr(value, "st_file_attributes", 0),
    )


def _is_link_or_reparse(value: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(value.st_mode) or bool(
        reparse_flag and getattr(value, "st_file_attributes", 0) & reparse_flag
    )


def _check_snapshot_entry(
    value: os.stat_result,
    *,
    directory: bool,
    require_readonly: bool = True,
) -> None:
    if _is_link_or_reparse(value):
        fail("snapshot_link_forbidden")
    if directory:
        if not stat.S_ISDIR(value.st_mode):
            fail("snapshot_path_not_allowed")
    elif not stat.S_ISREG(value.st_mode):
        fail("snapshot_entry_not_regular")
    if not directory and value.st_nlink != 1:
        fail("snapshot_multiple_hardlinks", f"nlink={value.st_nlink}")
    if require_readonly and stat.S_IMODE(value.st_mode) & (
        stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
    ):
        fail("snapshot_not_readonly")


def _read_snapshot_file_stable(path: Path) -> tuple[bytes, tuple[int, ...]]:
    try:
        before = path.lstat()
        _check_snapshot_entry(before, directory=False)
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            opened = os.fstat(descriptor)
            if _stat_signature(opened) != _stat_signature(before):
                fail("snapshot_changed_during_validation", path.name)
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(descriptor, min(65536, MAX_FILE_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    fail("snapshot_file_too_large", path.name)
            after = os.fstat(descriptor)
        finally:
            os.close(descriptor)
    except GateError:
        raise
    except FileNotFoundError:
        fail("snapshot_changed_during_validation", path.name)
    except OSError as error:
        fail("snapshot_file_unreadable", f"{path.name}: {error}")
    if _stat_signature(after) != _stat_signature(opened):
        fail("snapshot_changed_during_validation", path.name)
    return b"".join(chunks), _stat_signature(after)


def _snapshot_path_from_relative(relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not re.fullmatch(
        rf"{re.escape(SNAPSHOT_ROOT_NAME)}/release-([0-9a-f]{{64}})", relative_path
    ):
        fail("snapshot_path_not_allowed")
    path = WORK_DIR / Path(relative_path)
    if path.parent != WORK_DIR / SNAPSHOT_ROOT_NAME:
        fail("snapshot_path_not_allowed")
    return path


def _inspect_snapshot_root(
    snapshot_root: Path,
    *,
    allow_writable: bool = False,
) -> tuple[int, ...]:
    try:
        root_stat = snapshot_root.lstat()
        _check_snapshot_entry(
            root_stat,
            directory=True,
            require_readonly=not allow_writable,
        )
        root_entries = list(os.scandir(snapshot_root))
        for entry in root_entries:
            if not re.fullmatch(r"release-[0-9a-f]{64}", entry.name):
                fail("snapshot_entries_mismatch")
            entry_stat = (snapshot_root / entry.name).lstat()
            _check_snapshot_entry(entry_stat, directory=True)
    except GateError:
        raise
    except FileNotFoundError:
        fail("snapshot_missing")
    except OSError as error:
        fail("snapshot_unreadable", str(error))
    return _stat_signature(root_stat)


def validate_snapshot_exact(
    plan: SnapshotPlan,
    *,
    expected_root_stat: tuple[int, ...] | None = None,
) -> None:
    snapshot_root = WORK_DIR / SNAPSHOT_ROOT_NAME
    snapshot_path = _snapshot_path_from_relative(plan.relative_path)
    root_stat = _inspect_snapshot_root(snapshot_root)
    if expected_root_stat is not None and root_stat != expected_root_stat:
        fail("snapshot_changed_during_validation", SNAPSHOT_ROOT_NAME)
    try:
        directory_stat = snapshot_path.lstat()
        _check_snapshot_entry(directory_stat, directory=True)
        entries = list(os.scandir(snapshot_path))
    except GateError:
        raise
    except FileNotFoundError:
        fail("snapshot_missing")
    except OSError as error:
        fail("snapshot_unreadable", str(error))

    entry_stats: dict[str, tuple[int, ...]] = {}
    names: set[str] = set()
    for entry in entries:
        try:
            entry_stat = (snapshot_path / entry.name).lstat()
        except OSError as error:
            fail("snapshot_changed_during_validation", f"{entry.name}: {error}")
        _check_snapshot_entry(entry_stat, directory=False)
        names.add(entry.name)
        entry_stats[entry.name] = _stat_signature(entry_stat)
    if names != set(plan.files):
        fail("snapshot_entries_mismatch")

    for name, expected in plan.files.items():
        payload, stable_stat = _read_snapshot_file_stable(snapshot_path / name)
        if payload != expected:
            fail("snapshot_bytes_mismatch", name)
        if stable_stat != entry_stats[name]:
            fail("snapshot_changed_during_validation", name)

    try:
        final_directory_stat = snapshot_path.lstat()
        _check_snapshot_entry(final_directory_stat, directory=True)
        final_entries = list(os.scandir(snapshot_path))
    except GateError:
        raise
    except OSError as error:
        fail("snapshot_changed_during_validation", str(error))
    if _stat_signature(final_directory_stat) != _stat_signature(directory_stat):
        fail("snapshot_changed_during_validation", snapshot_path.name)
    if {entry.name for entry in final_entries} != names:
        fail("snapshot_entries_mismatch")
    for entry in final_entries:
        try:
            final_stat = (snapshot_path / entry.name).lstat()
        except OSError as error:
            fail("snapshot_changed_during_validation", f"{entry.name}: {error}")
        _check_snapshot_entry(final_stat, directory=False)
        if _stat_signature(final_stat) != entry_stats[entry.name]:
            fail("snapshot_changed_during_validation", entry.name)
    final_root_stat = _inspect_snapshot_root(snapshot_root)
    if final_root_stat != root_stat:
        fail("snapshot_changed_during_validation", SNAPSHOT_ROOT_NAME)


def publish_snapshot(plan: SnapshotPlan) -> None:
    snapshot_root = WORK_DIR / SNAPSHOT_ROOT_NAME
    if os.path.lexists(snapshot_root):
        _inspect_snapshot_root(snapshot_root)
    else:
        try:
            snapshot_root.mkdir()
            _inspect_snapshot_root(snapshot_root, allow_writable=True)
        except GateError:
            raise
        except OSError as error:
            fail("snapshot_write_failed", str(error))
    final_path = _snapshot_path_from_relative(plan.relative_path)
    if os.path.lexists(final_path):
        fail("snapshot_target_preexists", str(final_path))
    staging = snapshot_root / f".staging-{uuid.uuid4().hex}"
    try:
        staging.mkdir()
        for name, payload in plan.files.items():
            target = staging / name
            with target.open("xb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            target.chmod(0o444)
        try:
            os.replace(staging, final_path)
        except OSError as error:
            if os.path.lexists(final_path):
                fail("snapshot_target_preexists", str(final_path))
            fail("snapshot_write_failed", str(error))
        final_path.chmod(0o555)
        snapshot_root.chmod(0o555)
    except GateError:
        raise
    except OSError as error:
        fail("snapshot_write_failed", str(error))
    finally:
        if staging.exists():
            _safe_remove_tree(staging, snapshot_root, ".staging-")
    validate_snapshot_exact(plan)


def _validate_existing_receipt(payload: bytes, candidate: dict[str, Any], *, reviewed_at: datetime, now: datetime) -> dict[str, Any] | None:
    try:
        existing = load_unique_json(payload)
        if not isinstance(existing, dict) or set(existing) != RECEIPT_FIELDS:
            return None
        if canonical_json_bytes(existing) != payload:
            return None
        existing_time = parse_rfc3339(existing["verified_at"], code="invalid_existing_receipt_time")
    except (TypeError, ValueError, UnicodeError, GateError):
        return None
    if existing_time < reviewed_at or existing_time > now + timedelta(minutes=5):
        return None
    existing_security = {key: value for key, value in existing.items() if key != "verified_at"}
    candidate_security = {key: value for key, value in candidate.items() if key != "verified_at"}
    return existing if existing_security == candidate_security else None


def write_new_receipt(path: Path, receipt: dict[str, Any]) -> None:
    payload = canonical_bytes(receipt, kind="verification receipt")
    try:
        with path.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o444)
    except FileExistsError:
        fail("receipt_target_conflict", str(path))
    except OSError as error:
        fail("receipt_write_failed", str(error))


def command_preflight(_args: argparse.Namespace) -> None:
    validate_bindings()
    print("preflight_ok")


def command_canonicalize(args: argparse.Namespace) -> None:
    validate_controlled_root()
    output_path = require_fixed_path(args.output, WORK_DIR / RESPONSE_NAME, kind="output")
    bindings = validate_bindings()
    draft_payload = read_limited(Path(args.draft), kind="response")
    response = strict_json(draft_payload, kind="response draft")
    validate_response(response, request=bindings.request, signers=bindings.signers, now=datetime.now(timezone.utc))
    write_atomic(output_path, canonical_bytes(response, kind="response"))
    print("response_canonicalized")


def _receipt_for_verification(
    bindings: Bindings,
    response: dict[str, Any],
    response_payload: bytes,
    signature_payload: bytes,
    plan: SnapshotPlan,
    verified_now: datetime,
) -> dict[str, Any]:
    local_voice_test_unlocked = response["decision"] == "approved"
    return {
        "allowed_signers_sha256": sha256_bytes(bindings.registry_payload),
        "content_id": CONTENT_ID,
        "decision": response["decision"],
        "handoff_sha256": ARTIFACTS["internal-originality-self-review-handoff-v04.md"][1],
        "local_voice_input_policy": "verified_snapshot_revalidate_on_local_voice_consume",
        "local_voice_input_root": plan.relative_path if local_voice_test_unlocked else None,
        "local_voice_target": "voice_brief_and_local_indextts",
        "local_voice_test_unlocked": local_voice_test_unlocked,
        "narration_sha256": ARTIFACTS["narration-v04-self-review.txt"][1],
        "production_unlocked": False,
        "request_sha256": sha256_bytes(bindings.request_payload),
        "requires_consumer_revalidation": True,
        "response_sha256": sha256_bytes(response_payload),
        "review_id": response["review_id"],
        "reviewer_identity": response["reviewer_identity"],
        "schema": "internal-originality-self-review-verification-receipt-v1",
        "signature_sha256": sha256_bytes(signature_payload),
        "signing_key_fingerprint": response["signing_key_fingerprint"],
        "signing_namespace": NAMESPACE,
        "snapshot_manifest_sha256": plan.manifest_sha256,
        "snapshot_path": plan.relative_path,
        "snapshot_release_sha256": plan.release_sha256,
        "storyboard_sha256": ARTIFACTS["storyboard-v04-self-review.md"][1],
        "verified_at": verified_now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "version": VERSION,
    }


def command_verify(args: argparse.Namespace) -> None:
    validate_controlled_root()
    response_path = require_fixed_path(args.response, WORK_DIR / RESPONSE_NAME, kind="response")
    signature_path = require_fixed_path(args.signature, WORK_DIR / SIGNATURE_NAME, kind="signature")
    receipt_path = require_fixed_path(args.receipt, WORK_DIR / RECEIPT_NAME, kind="receipt")
    bindings = validate_bindings()
    response_payload = read_limited(response_path, kind="response")
    response = strict_json(response_payload, kind="response")
    if canonical_bytes(response, kind="response") != response_payload:
        fail("response_not_canonical_json")
    validation_time = datetime.now(timezone.utc)
    validate_response(response, request=bindings.request, signers=bindings.signers, now=validation_time)
    selected_signer = select_response_signer(response, bindings.signers)
    signature_payload = read_limited(signature_path, kind="signature")
    verify_detached_signature(response, response_payload, signature_payload, selected_signer)
    recheck_active_inputs(bindings, response_payload=response_payload, signature_payload=signature_payload)
    plan = build_snapshot_plan(bindings, response, response_payload, signature_payload)
    verified_now = datetime.now(timezone.utc)
    receipt = _receipt_for_verification(
        bindings, response, response_payload, signature_payload, plan, verified_now
    )
    reviewed_at = parse_rfc3339(response["reviewed_at"], code="invalid_reviewed_at")
    if os.path.lexists(receipt_path):
        if receipt_path.is_symlink():
            fail("receipt_target_conflict", str(receipt_path))
        existing_payload = read_limited(receipt_path, kind="receipt")
        existing = _validate_existing_receipt(
            existing_payload,
            receipt,
            reviewed_at=reviewed_at,
            now=verified_now,
        )
        if existing is None:
            fail("receipt_target_conflict", str(receipt_path))
        validate_snapshot_exact(plan)
        recheck_active_inputs(bindings, response_payload=response_payload, signature_payload=signature_payload)
        print("verification_ok")
        return

    publish_snapshot(plan)
    recheck_active_inputs(bindings, response_payload=response_payload, signature_payload=signature_payload)
    validate_snapshot_exact(plan)
    write_new_receipt(receipt_path, receipt)
    print("verification_ok")


def _load_canonical_receipt(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        fail("invalid_receipt", "symbolic links are forbidden")
    payload = read_limited(path, kind="receipt")
    receipt = strict_json(payload, kind="receipt")
    if not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS:
        fail("invalid_receipt", "unexpected fields")
    if canonical_bytes(receipt, kind="receipt") != payload:
        fail("invalid_receipt", "receipt is not canonical JSON")
    parse_rfc3339(receipt["verified_at"], code="invalid_receipt_time")
    return receipt


def _consumer_snapshot_plan(receipt: dict[str, Any]) -> SnapshotPlan:
    required_text = {
        "allowed_signers_sha256", "handoff_sha256", "narration_sha256",
        "request_sha256", "response_sha256", "review_id", "signature_sha256",
        "snapshot_manifest_sha256", "snapshot_path", "snapshot_release_sha256",
        "storyboard_sha256",
    }
    if any(not isinstance(receipt.get(field), str) for field in required_text):
        fail("invalid_receipt", "invalid binding field type")
    hash_fields = required_text - {"review_id", "snapshot_path"}
    if any(not re.fullmatch(r"[0-9a-f]{64}", receipt[field]) for field in hash_fields):
        fail("invalid_receipt", "invalid SHA-256 field")
    if (
        receipt["schema"] != "internal-originality-self-review-verification-receipt-v1"
        or receipt["content_id"] != CONTENT_ID
        or receipt["version"] != VERSION
        or receipt["decision"] != "approved"
        or receipt["production_unlocked"] is not False
        or receipt["local_voice_test_unlocked"] is not True
        or receipt["local_voice_target"] != "voice_brief_and_local_indextts"
        or receipt["requires_consumer_revalidation"] is not True
        or receipt["local_voice_input_policy"]
        != "verified_snapshot_revalidate_on_local_voice_consume"
        or receipt["local_voice_input_root"] != receipt["snapshot_path"]
    ):
        fail("local_voice_input_not_authorized")
    snapshot_path = _snapshot_path_from_relative(receipt["snapshot_path"])
    release_binding = canonical_bytes(
        {
            "manifest_sha256": receipt["snapshot_manifest_sha256"],
            "response_sha256": receipt["response_sha256"],
            "review_id_sha256": sha256_bytes(receipt["review_id"].encode("utf-8")),
            "schema": "internal-originality-self-review-release-binding-v1",
        },
        kind="snapshot release binding",
    )
    release_sha256 = sha256_bytes(release_binding)
    if (
        receipt["snapshot_release_sha256"] != release_sha256
        or snapshot_path.name != f"release-{release_sha256}"
    ):
        fail("snapshot_release_binding_mismatch")

    manifest_payload, _manifest_stat = _read_snapshot_file_stable(
        snapshot_path / SNAPSHOT_MANIFEST_NAME
    )
    if sha256_bytes(manifest_payload) != receipt["snapshot_manifest_sha256"]:
        fail("snapshot_manifest_hash_mismatch")
    manifest = strict_json(manifest_payload, kind="snapshot manifest")
    expected_names = {REQUEST_NAME, REGISTRY_NAME, RESPONSE_NAME, SIGNATURE_NAME, *ARTIFACTS}
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"content_id", "files", "schema", "version"}
        or manifest["content_id"] != CONTENT_ID
        or manifest["schema"] != "internal-originality-self-review-snapshot-manifest-v1"
        or manifest["version"] != VERSION
        or not isinstance(manifest["files"], dict)
        or set(manifest["files"]) != expected_names
        or canonical_bytes(manifest, kind="snapshot manifest") != manifest_payload
    ):
        fail("invalid_snapshot_manifest")

    receipt_hashes = {
        REQUEST_NAME: receipt["request_sha256"],
        REGISTRY_NAME: receipt["allowed_signers_sha256"],
        RESPONSE_NAME: receipt["response_sha256"],
        SIGNATURE_NAME: receipt["signature_sha256"],
        "narration-v04-self-review.txt": receipt["narration_sha256"],
        "storyboard-v04-self-review.md": receipt["storyboard_sha256"],
        "internal-originality-self-review-handoff-v04.md": receipt["handoff_sha256"],
    }
    expected_roles = {
        REQUEST_NAME: "request",
        REGISTRY_NAME: "allowed_signers",
        RESPONSE_NAME: "response",
        SIGNATURE_NAME: "signature",
        "narration-v04-self-review.txt": "frozen_artifact",
        "storyboard-v04-self-review.md": "frozen_artifact",
        "internal-originality-self-review-handoff-v04.md": "frozen_artifact",
    }
    files: dict[str, bytes] = {SNAPSHOT_MANIFEST_NAME: manifest_payload}
    for name in sorted(expected_names):
        descriptor = manifest["files"].get(name)
        if (
            not isinstance(descriptor, dict)
            or set(descriptor) != {"bytes", "role", "sha256"}
            or not isinstance(descriptor["bytes"], int)
            or descriptor["bytes"] < 0
            or descriptor["role"] != expected_roles[name]
            or not isinstance(descriptor["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", descriptor["sha256"])
        ):
            fail("invalid_snapshot_manifest", name)
        payload, _file_stat = _read_snapshot_file_stable(snapshot_path / name)
        if len(payload) != descriptor["bytes"] or sha256_bytes(payload) != descriptor["sha256"]:
            fail("snapshot_bytes_mismatch", name)
        if descriptor["sha256"] != receipt_hashes[name]:
            fail("snapshot_receipt_binding_mismatch", name)
        files[name] = payload
    return SnapshotPlan(
        relative_path=receipt["snapshot_path"],
        manifest_sha256=receipt["snapshot_manifest_sha256"],
        release_sha256=release_sha256,
        files=files,
    )


def validate_consumer_authorization_chain(
    receipt: dict[str, Any], plan: SnapshotPlan
) -> None:
    request_payload = plan.files[REQUEST_NAME]
    if len(request_payload) != REQUEST_BYTES or sha256_bytes(request_payload) != REQUEST_SHA256:
        fail("request_binding_mismatch", REQUEST_NAME)
    request = strict_json(request_payload, kind="snapshot request")
    if not isinstance(request, dict) or canonical_bytes(request, kind="snapshot request") != request_payload:
        fail("request_not_canonical_json")

    artifact_payloads: dict[str, bytes] = {}
    for name, (expected_bytes, expected_sha256) in ARTIFACTS.items():
        payload = plan.files[name]
        if len(payload) != expected_bytes or sha256_bytes(payload) != expected_sha256:
            fail("frozen_artifact_binding_mismatch", name)
        artifact_payloads[name] = payload

    signers, registry_payload = load_signers(plan.files[REGISTRY_NAME])
    bindings = Bindings(
        request=request,
        request_payload=request_payload,
        artifact_payloads=artifact_payloads,
        signers=signers,
        registry_payload=registry_payload,
    )
    response_payload = plan.files[RESPONSE_NAME]
    response = strict_json(response_payload, kind="snapshot response")
    if canonical_bytes(response, kind="snapshot response") != response_payload:
        fail("response_not_canonical_json")
    validation_time = datetime.now(timezone.utc)
    validate_response(
        response,
        request=request,
        signers=signers,
        now=validation_time,
    )
    signer = select_response_signer(response, signers)
    signature_payload = plan.files[SIGNATURE_NAME]
    verify_detached_signature(response, response_payload, signature_payload, signer)

    reviewed_at = parse_rfc3339(response["reviewed_at"], code="invalid_reviewed_at")
    verified_at = parse_rfc3339(receipt["verified_at"], code="invalid_receipt_time")
    if verified_at < reviewed_at or verified_at > validation_time + timedelta(minutes=5):
        fail("invalid_receipt_time")
    derived_receipt = _receipt_for_verification(
        bindings,
        response,
        response_payload,
        signature_payload,
        plan,
        verified_at,
    )
    if receipt != derived_receipt:
        fail("receipt_authorization_binding_mismatch")


def load_authenticated_local_voice_input() -> AuthenticatedLocalVoiceInput:
    validate_controlled_root()
    receipt = _load_canonical_receipt(WORK_DIR / RECEIPT_NAME)
    root_stat = _inspect_snapshot_root(WORK_DIR / SNAPSHOT_ROOT_NAME)
    plan = _consumer_snapshot_plan(receipt)
    validate_snapshot_exact(plan, expected_root_stat=root_stat)
    validate_consumer_authorization_chain(receipt, plan)
    narration_bytes = plan.files["narration-v04-self-review.txt"]
    envelope = {
        "allowed_signers_sha256": receipt["allowed_signers_sha256"],
        "content_id": receipt["content_id"],
        "narration_base64": base64.b64encode(narration_bytes).decode("ascii"),
        "narration_bytes": len(narration_bytes),
        "narration_sha256": receipt["narration_sha256"],
        "receipt_sha256": sha256_bytes(canonical_bytes(receipt, kind="receipt")),
        "request_sha256": receipt["request_sha256"],
        "response_sha256": receipt["response_sha256"],
        "review_id": receipt["review_id"],
        "schema": "local-voice-input-authenticated-envelope-v1",
        "signature_sha256": receipt["signature_sha256"],
        "signing_key_fingerprint": receipt["signing_key_fingerprint"],
        "snapshot_manifest_sha256": receipt["snapshot_manifest_sha256"],
        "snapshot_release_sha256": receipt["snapshot_release_sha256"],
        "target": receipt["local_voice_target"],
        "version": receipt["version"],
    }
    return AuthenticatedLocalVoiceInput(
        narration_bytes=narration_bytes,
        envelope_payload=canonical_bytes(envelope, kind="local voice input envelope"),
    )


def command_validate_local_voice_input(_args: argparse.Namespace) -> None:
    authenticated = load_authenticated_local_voice_input()
    sys.stdout.buffer.write(authenticated.envelope_payload)


def command_validate_production_input(_args: argparse.Namespace) -> None:
    fail("broad_production_not_authorized")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    preflight = subparsers.add_parser("preflight")
    preflight.set_defaults(handler=command_preflight)
    canonicalize = subparsers.add_parser("canonicalize-response")
    canonicalize.add_argument("--draft", required=True)
    canonicalize.add_argument("--output", required=True)
    canonicalize.set_defaults(handler=command_canonicalize)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--response", required=True)
    verify.add_argument("--signature", required=True)
    verify.add_argument("--receipt", required=True)
    verify.set_defaults(handler=command_verify)
    local_consume = subparsers.add_parser("validate-local-voice-input")
    local_consume.set_defaults(handler=command_validate_local_voice_input)
    production_consume = subparsers.add_parser("validate-production-input")
    production_consume.set_defaults(handler=command_validate_production_input)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.handler(args)
    except GateError as error:
        suffix = f": {error.detail}" if error.detail else ""
        print(f"ERROR {error.code}{suffix}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
