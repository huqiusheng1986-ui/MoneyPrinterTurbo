from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


SOURCE_V04 = Path(__file__).resolve().parent
SOURCE_REPO = next(
    parent
    for parent in SOURCE_V04.parents
    if (parent / "integrations/health_trend_intelligence/src/health_trend_intelligence/canonical.py").is_file()
)
FIXED_FILES = (
    "internal-originality-self-review-request-v04.json",
    "narration-v04-self-review.txt",
    "storyboard-v04-self-review.md",
    "internal-originality-self-review-handoff-v04.md",
)
NAMESPACE = "moneyprinter-internal-originality-self-review-v1"
EXPECTED_SIGNER_FINGERPRINT = "SHA256:FfNeceoe/rlIHNwiOjo/7oE6r2VnpS7O3O2fUoImmJI"
REQUEST_SHA256 = "22c1037f1b9fc5e751be6736aead40a4b9c5a5649b2c48023861859ceeb16426"
HANDOFF_SHA256 = "f1b34bdae5b24e43b452e90253401964e1f9a3e9732c5b41ad4c1144d9d791a3"
LIMITATIONS = "本记录属于制作方内部自审，不构成独立外审，也不能证明外部原创性。"


def fingerprint(public_key_line: str) -> str:
    key_blob = base64.b64decode(public_key_line.split()[1], validate=True)
    digest = base64.b64encode(hashlib.sha256(key_blob).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{digest}"


class Fixture:
    def __init__(self) -> None:
        self.temp_base = Path(tempfile.gettempdir()).resolve()
        self.root = Path(tempfile.mkdtemp(prefix="mpt-originality-self-review-gate-v04-")).resolve()
        if self.root.parent != self.temp_base:
            raise AssertionError(f"test root is not directly under system temp: {self.root}")
        self.repo = self.root / "MoneyPrinterTurbo"
        self.v04 = self.repo / "09_\u6cdb\u5065\u5eb7\u65e5\u66f4" / "work" / "HC20260821-001" / "review_pending" / "v04"
        self.canonical_dir = self.repo / "integrations" / "health_trend_intelligence" / "src" / "health_trend_intelligence"
        self.v04.mkdir(parents=True)
        self.canonical_dir.mkdir(parents=True)
        for name in FIXED_FILES:
            shutil.copy2(SOURCE_V04 / name, self.v04 / name)
        shutil.copy2(
            SOURCE_REPO / "integrations/health_trend_intelligence/src/health_trend_intelligence/canonical.py",
            self.canonical_dir / "canonical.py",
        )
        gate = SOURCE_V04 / "internal-originality-self-review-gate-v04.py"
        if gate.is_file():
            shutil.copy2(gate, self.v04 / gate.name)
        self.registry = self.v04 / "internal-originality-self-review-allowed-signers"
        self.registry.write_text("# intentionally empty\n", encoding="utf-8")
        self.private_key = self.root / "reviewer_test_key"
        self.identity = "hu-qiusheng"

    def cleanup(self) -> None:
        resolved = self.root.resolve()
        if resolved.parent != self.temp_base or not resolved.name.startswith("mpt-originality-self-review-gate-v04-"):
            raise AssertionError(f"refusing unsafe cleanup target: {resolved}")
        def make_writable_and_retry(function: object, path: str, _error: object) -> None:
            os.chmod(path, 0o700)
            function(path)  # type: ignore[operator]

        shutil.rmtree(resolved, onerror=make_writable_and_retry)

    def run(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, str(self.v04 / "internal-originality-self-review-gate-v04.py"), *args],
            cwd=self.v04,
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def generate_reviewer(self, identity: str | None = None) -> None:
        if identity is not None:
            self.identity = identity
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test-only", "-f", str(self.private_key)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        public = self.private_key.with_suffix(".pub").read_text(encoding="ascii").strip()
        self.public_key = public
        self.key_fingerprint = fingerprint(public)
        key_type, key_data, *_ = public.split()
        self.registry.write_text(
            f'{self.identity} namespaces="{NAMESPACE}" {key_type} {key_data} test-only\n',
            encoding="ascii",
        )

    def response(self, **updates: object) -> dict[str, object]:
        issued = datetime.fromisoformat("2026-08-24T08:23:01+08:00")
        reviewed = max(datetime.now(timezone.utc) - timedelta(minutes=1), issued.astimezone(timezone.utc))
        result: dict[str, object] = {
            "conflict_of_interest_disclosed": True,
            "content_id": "HC20260821-001",
            "decision": "approved",
            "handoff_sha256": HANDOFF_SHA256,
            "independence_waived": True,
            "independent_from_production": False,
            "limitations": LIMITATIONS,
            "local_voice_target_acknowledged": True,
            "narration_sha256": "0607af00bf01a875ae9fa53b8564572fbd78fa46b6608ce9e239be6b5874849e",
            "notes": "Internal self-review test basis recorded.",
            "policy_change_acknowledged": True,
            "request_sha256": REQUEST_SHA256,
            "review_id": str(uuid.uuid4()),
            "review_mode": "internal_self_review",
            "reviewed_all_frozen_artifacts": True,
            "reviewed_at": reviewed.isoformat().replace("+00:00", "Z"),
            "reviewer_identity": self.identity,
            "reviewer_name": "胡秋生",
            "reviewer_role": "producer_self_reviewer",
            "schema": "internal-originality-self-review-response-v1",
            "scope": "originality",
            "signature_algorithm": "Ed25519",
            "signature_file": "internal-originality-self-review-response-v04.json.sig",
            "signing_key_fingerprint": self.key_fingerprint,
            "signing_namespace": NAMESPACE,
            "storyboard_sha256": "659ca99fabbaeb2903ba5f8dce507cb67b2b3e1214f329363e9565dc90a7a4b7",
            "version": "v04",
        }
        result.update(updates)
        return result

    def canonicalize(self, response: dict[str, object] | None = None) -> tuple[subprocess.CompletedProcess[bytes], Path]:
        draft = self.root / "draft.json"
        output = self.v04 / "internal-originality-self-review-response-v04.json"
        draft.write_text(json.dumps(response or self.response(), ensure_ascii=False), encoding="utf-8")
        return self.run("canonicalize-response", "--draft", str(draft), "--output", str(output)), output

    def sign(self, response: Path) -> Path:
        subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", str(self.private_key), "-n", NAMESPACE, str(response)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return Path(f"{response}.sig")


class OriginalityReviewGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = Fixture()

    def tearDown(self) -> None:
        self.fixture.cleanup()

    def assert_failed_with(self, result: subprocess.CompletedProcess[bytes], token: str) -> None:
        combined = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn(token, combined)

    def test_preflight_rejects_empty_registry(self) -> None:
        self.assert_failed_with(self.fixture.run("preflight"), "missing_self_reviewer_key")

    def test_preflight_accepts_only_registered_hu_qiusheng(self) -> None:
        self.fixture.generate_reviewer()
        result = self.fixture.run("preflight")
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))

        key_type, key_data, *_ = self.fixture.public_key.split()
        self.fixture.registry.write_text(
            f'other-reviewer namespaces="{NAMESPACE}" {key_type} {key_data} test-only\n',
            encoding="ascii",
        )
        self.assert_failed_with(self.fixture.run("preflight"), "self_reviewer_identity_required")

    def test_canonicalize_rejects_unregistered_fingerprint(self) -> None:
        self.fixture.generate_reviewer()
        result, _ = self.fixture.canonicalize(
            self.fixture.response(signing_key_fingerprint="SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
        )
        self.assert_failed_with(result, "signing_key_fingerprint_mismatch")

    def test_canonicalize_requires_every_non_independence_disclosure(self) -> None:
        self.fixture.generate_reviewer()
        inverted = {
            "review_mode": "external_review",
            "independent_from_production": True,
            "independence_waived": False,
            "conflict_of_interest_disclosed": False,
            "reviewer_identity": "other-reviewer",
            "reviewer_name": "Other Reviewer",
            "reviewer_role": "independent_reviewer",
            "policy_change_acknowledged": False,
            "local_voice_target_acknowledged": False,
            "limitations": "Independent review.",
        }
        for field, value in inverted.items():
            with self.subTest(field=field):
                result, _ = self.fixture.canonicalize(self.fixture.response(**{field: value}))
                self.assert_failed_with(result, "response_binding_mismatch")

    def test_canonicalize_rejects_invalid_decision(self) -> None:
        self.fixture.generate_reviewer()
        result, _ = self.fixture.canonicalize(self.fixture.response(decision="approve"))
        self.assert_failed_with(result, "invalid_decision")

    def test_canonicalize_requires_nonempty_notes_for_every_decision(self) -> None:
        self.fixture.generate_reviewer()
        for decision in ("approved", "changes_required", "rejected"):
            with self.subTest(decision=decision):
                result, _ = self.fixture.canonicalize(
                    self.fixture.response(decision=decision, notes="   ")
                )
                self.assert_failed_with(result, "notes_required")

    def test_policy_acknowledgement_without_content_decision_never_unlocks(self) -> None:
        self.fixture.generate_reviewer()
        result, _ = self.fixture.canonicalize(
            self.fixture.response(decision="REPLACE_WITH_approved_changes_required_OR_rejected")
        )
        self.assert_failed_with(result, "placeholder_value")
        self.assertFalse(
            (self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json").exists()
        )

    def test_canonicalize_rejects_future_review_time(self) -> None:
        self.fixture.generate_reviewer()
        future = (datetime.now(timezone.utc) + timedelta(minutes=6)).isoformat().replace("+00:00", "Z")
        result, _ = self.fixture.canonicalize(self.fixture.response(reviewed_at=future))
        self.assert_failed_with(result, "reviewed_at_too_far_in_future")

    def test_canonicalize_rejects_placeholder_extra_duplicate_and_nonfinite_fields(self) -> None:
        self.fixture.generate_reviewer()
        cases = [
            (self.fixture.response(reviewer_name="REPLACE_WITH_REAL_REVIEWER_NAME"), "placeholder_value"),
            ({**self.fixture.response(), "extra": 1}, "invalid_response_fields"),
        ]
        for payload, token in cases:
            with self.subTest(token=token):
                result, _ = self.fixture.canonicalize(payload)
                self.assert_failed_with(result, token)

        draft = self.fixture.root / "bad-draft.json"
        output = self.fixture.v04 / "internal-originality-self-review-response-v04.json"
        valid_text = json.dumps(self.fixture.response(), ensure_ascii=False)
        draft.write_text(valid_text[:-1] + ',"notes":"duplicate"}', encoding="utf-8")
        self.assert_failed_with(
            self.fixture.run("canonicalize-response", "--draft", str(draft), "--output", str(output)),
            "invalid_json",
        )
        draft.write_text(valid_text[:-1] + ',"extra":NaN}', encoding="utf-8")
        self.assert_failed_with(
            self.fixture.run("canonicalize-response", "--draft", str(draft), "--output", str(output)),
            "invalid_json",
        )

    def test_positive_end_to_end_writes_bound_canonical_receipt(self) -> None:
        self.fixture.generate_reviewer()
        preflight = self.fixture.run("preflight")
        self.assertEqual(
            preflight.returncode,
            0,
            (preflight.stdout + preflight.stderr).decode("utf-8", errors="replace"),
        )
        canonicalized, response = self.fixture.canonicalize()
        self.assertEqual(
            canonicalized.returncode,
            0,
            (canonicalized.stdout + canonicalized.stderr).decode("utf-8", errors="replace"),
        )
        signature = self.fixture.sign(response)
        receipt = self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json"
        verified = self.fixture.run(
            "verify", "--response", str(response), "--signature", str(signature), "--receipt", str(receipt)
        )
        self.assertEqual(
            verified.returncode,
            0,
            (verified.stdout + verified.stderr).decode("utf-8", errors="replace"),
        )
        payload = receipt.read_bytes()
        parsed = json.loads(payload)
        self.assertEqual(payload, (json.dumps(parsed, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode())
        self.assertEqual(parsed["request_sha256"], REQUEST_SHA256)
        self.assertEqual(parsed["response_sha256"], hashlib.sha256(response.read_bytes()).hexdigest())
        self.assertEqual(parsed["signature_sha256"], hashlib.sha256(signature.read_bytes()).hexdigest())
        self.assertFalse(parsed["production_unlocked"])
        self.assertTrue(parsed["local_voice_test_unlocked"])
        self.assertEqual(parsed["local_voice_target"], "voice_brief_and_local_indextts")
        local = self.fixture.run("validate-local-voice-input")
        self.assertEqual(local.returncode, 0, (local.stdout + local.stderr).decode(errors="replace"))
        envelope = json.loads(local.stdout)
        self.assertEqual(
            local.stdout,
            (json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode(),
        )
        self.assertEqual(
            set(envelope),
            {
                "allowed_signers_sha256", "content_id", "narration_base64",
                "narration_bytes", "narration_sha256", "receipt_sha256",
                "request_sha256", "response_sha256", "review_id", "schema",
                "signature_sha256", "signing_key_fingerprint",
                "snapshot_manifest_sha256", "snapshot_release_sha256", "target",
                "version",
            },
        )
        self.assertEqual(envelope["schema"], "local-voice-input-authenticated-envelope-v1")
        self.assertEqual(envelope["target"], "voice_brief_and_local_indextts")
        self.assertNotIn("snapshot_path", envelope)
        narration = (self.fixture.v04 / "narration-v04-self-review.txt").read_bytes()
        self.assertEqual(base64.b64decode(envelope["narration_base64"], validate=True), narration)
        self.assertEqual(envelope["narration_bytes"], len(narration))
        self.assertEqual(envelope["narration_sha256"], hashlib.sha256(narration).hexdigest())
        self.assertEqual(envelope["receipt_sha256"], hashlib.sha256(receipt.read_bytes()).hexdigest())
        self.assert_failed_with(
            self.fixture.run("validate-production-input"),
            "broad_production_not_authorized",
        )

    def test_verify_rejects_modified_response(self) -> None:
        self.fixture.generate_reviewer()
        result, response = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        signature = self.fixture.sign(response)
        changed = self.fixture.response(decision="rejected", notes="Rejected after modification test.")
        response.write_bytes((json.dumps(changed, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode())
        receipt = self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json"
        self.assert_failed_with(
            self.fixture.run("verify", "--response", str(response), "--signature", str(signature), "--receipt", str(receipt)),
            "signature_verification_failed",
        )
        self.assertFalse(receipt.exists())

    def test_verify_rejects_missing_or_mismatched_signature(self) -> None:
        self.fixture.generate_reviewer()
        result, response = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        missing = Path(f"{response}.sig")
        receipt = self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json"
        self.assert_failed_with(
            self.fixture.run("verify", "--response", str(response), "--signature", str(missing), "--receipt", str(receipt)),
            "signature_file_not_found",
        )
        other = self.fixture.root / "other.txt"
        other.write_text("different signed bytes", encoding="utf-8")
        wrong_signature = self.fixture.sign(other)
        expected_signature = Path(f"{response}.sig")
        shutil.copy2(wrong_signature, expected_signature)
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(response),
                "--signature",
                str(expected_signature),
                "--receipt",
                str(receipt),
            ),
            "signature_verification_failed",
        )

    def test_nonapproval_decisions_create_locked_records_that_cannot_be_consumed(self) -> None:
        for decision in ("changes_required", "rejected"):
            with self.subTest(decision=decision):
                self.fixture.cleanup()
                self.fixture = Fixture()
                self.fixture.generate_reviewer()
                result, response = self.fixture.canonicalize(
                    self.fixture.response(decision=decision, notes=f"{decision} test basis.")
                )
                self.assertEqual(result.returncode, 0)
                signature = self.fixture.sign(response)
                receipt = self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json"
                verified = self.fixture.run(
                    "verify", "--response", str(response), "--signature", str(signature), "--receipt", str(receipt)
                )
                self.assertEqual(verified.returncode, 0)
                parsed = json.loads(receipt.read_bytes())
                self.assertFalse(parsed["production_unlocked"])
                self.assertFalse(parsed["local_voice_test_unlocked"])
                self.assert_failed_with(
                    self.fixture.run("validate-local-voice-input"),
                    "local_voice_input_not_authorized",
                )

    def test_verify_refuses_to_overwrite_different_receipt(self) -> None:
        self.fixture.generate_reviewer()
        result, response = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        signature = self.fixture.sign(response)
        receipt = self.fixture.v04 / "internal-originality-self-review-verification-receipt-v04.json"
        original = b"{}\n"
        receipt.write_bytes(original)
        self.assert_failed_with(
            self.fixture.run(
                "verify", "--response", str(response), "--signature", str(signature), "--receipt", str(receipt)
            ),
            "receipt_target_conflict",
        )
        self.assertEqual(receipt.read_bytes(), original)

    def test_limits_and_frozen_artifact_binding_fail_closed(self) -> None:
        self.fixture.generate_reviewer()
        narration = self.fixture.v04 / "narration-v04-self-review.txt"
        narration.write_bytes(narration.read_bytes() + b"changed")
        self.assert_failed_with(self.fixture.run("preflight"), "frozen_artifact_binding_mismatch")
        shutil.copy2(SOURCE_V04 / narration.name, narration)

        oversized = self.fixture.root / "oversized-draft.json"
        oversized.write_bytes(b" " * (4 * 1024 * 1024 + 1))
        output = self.fixture.v04 / "internal-originality-self-review-response-v04.json"
        self.assert_failed_with(
            self.fixture.run(
                "canonicalize-response", "--draft", str(oversized), "--output", str(output)
            ),
            "response_file_too_large",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
