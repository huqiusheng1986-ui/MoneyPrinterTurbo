from __future__ import annotations

import base64
import importlib.util
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE_TEST_PATH = HERE / "test-internal-originality-self-review-gate-v04.py"
BASE_SPEC = importlib.util.spec_from_file_location("originality_gate_base_tests", BASE_TEST_PATH)
if BASE_SPEC is None or BASE_SPEC.loader is None:
    raise RuntimeError("unable to load base test helpers")
BASE = importlib.util.module_from_spec(BASE_SPEC)
sys.modules[BASE_SPEC.name] = BASE
BASE_SPEC.loader.exec_module(BASE)

Fixture = BASE.Fixture
NAMESPACE = BASE.NAMESPACE
EXPECTED_SIGNER_FINGERPRINT = BASE.EXPECTED_SIGNER_FINGERPRINT
RESPONSE_NAME = "internal-originality-self-review-response-v04.json"
SIGNATURE_NAME = f"{RESPONSE_NAME}.sig"
RECEIPT_NAME = "internal-originality-self-review-verification-receipt-v04.json"
MANIFEST_NAME = "internal-originality-self-review-snapshot-manifest-v04.json"


def canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")


class OriginalityReviewGateHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = Fixture()

    def tearDown(self) -> None:
        self.fixture.cleanup()

    @property
    def response_path(self) -> Path:
        return self.fixture.v04 / RESPONSE_NAME

    @property
    def signature_path(self) -> Path:
        return self.fixture.v04 / SIGNATURE_NAME

    @property
    def receipt_path(self) -> Path:
        return self.fixture.v04 / RECEIPT_NAME

    def assert_failed_with(self, result: subprocess.CompletedProcess[bytes], token: str) -> None:
        combined = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn(token, combined)

    def prepare_signed_response(self, response: dict[str, object] | None = None) -> None:
        result, output = self.fixture.canonicalize(response)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))
        self.assertEqual(output, self.response_path)
        self.assertEqual(self.fixture.sign(output), self.signature_path)

    def write_registry(
        self,
        *,
        principals: str | None = None,
        options: str | None = None,
        public_key: str | None = None,
    ) -> None:
        key_type, key_data, *_ = (public_key or self.fixture.public_key).split()
        principals = principals or self.fixture.identity
        options = options or f'namespaces="{NAMESPACE}"'
        self.fixture.registry.write_text(
            f"{principals} {options} {key_type} {key_data} test-only\n",
            encoding="ascii",
        )

    def load_gate_module(self) -> types.ModuleType:
        module_path = self.fixture.v04 / "internal-originality-self-review-gate-v04.py"
        return self.load_gate_module_at(module_path)

    def load_gate_module_at(self, module_path: Path) -> types.ModuleType:
        name = f"originality_gate_under_test_{uuid.uuid4().hex}"
        spec = importlib.util.spec_from_file_location(name, module_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("unable to import gate copy")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    def load_live_gate_module(self) -> types.ModuleType:
        return self.load_gate_module_at(HERE / "internal-originality-self-review-gate-v04.py")

    def generate_secondary_key(self, key_type: str) -> tuple[Path, str]:
        key = self.fixture.root / f"secondary_{key_type}_key"
        command = ["ssh-keygen", "-q", "-t", key_type, "-N", "", "-f", str(key)]
        if key_type == "rsa":
            command[4:4] = ["-b", "2048"]
        subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return key, key.with_suffix(".pub").read_text(encoding="ascii").strip()

    def write_mixed_registry(self, secondary_line: str, *, constrained_primary: bool = False) -> None:
        primary_type, primary_data, *_ = self.fixture.public_key.split()
        if constrained_primary:
            primary_options = (
                f'namespaces="{NAMESPACE}",valid-after="20260801Z",valid-before="20991231Z"'
            )
        else:
            primary_options = f'namespaces="{NAMESPACE}"'
        primary_line = (
            f"{self.fixture.identity} {primary_options} "
            f"{primary_type} {primary_data} primary-qualified"
        )
        self.fixture.registry.write_text(
            f"{primary_line}\n{secondary_line.rstrip()}\n",
            encoding="ascii",
        )

    def sign_with_key(self, key: Path) -> None:
        if self.signature_path.exists():
            self.signature_path.unlink()
        subprocess.run(
            [
                "ssh-keygen",
                "-Y",
                "sign",
                "-f",
                str(key),
                "-n",
                NAMESPACE,
                str(self.response_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        self.assertTrue(self.signature_path.is_file())

    def verify_fixed_files(self) -> subprocess.CompletedProcess[bytes]:
        return self.fixture.run(
            "verify",
            "--response",
            str(self.response_path),
            "--signature",
            str(self.signature_path),
            "--receipt",
            str(self.receipt_path),
        )

    def test_mixed_registry_cannot_verify_with_secondary_key_without_namespaces(self) -> None:
        self.fixture.generate_reviewer()
        secondary_key, secondary_public = self.generate_secondary_key("ed25519")
        secondary_type, secondary_data, *_ = secondary_public.split()
        self.write_mixed_registry(
            f"{self.fixture.identity} {secondary_type} {secondary_data} secondary-unrestricted"
        )
        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.sign_with_key(secondary_key)
        self.assert_failed_with(self.verify_fixed_files(), "signature_verification_failed")
        self.assertFalse(self.receipt_path.exists())

    def test_mixed_registry_cannot_verify_with_secondary_namespace_superset(self) -> None:
        self.fixture.generate_reviewer()
        secondary_key, secondary_public = self.generate_secondary_key("ed25519")
        secondary_type, secondary_data, *_ = secondary_public.split()
        self.write_mixed_registry(
            f'{self.fixture.identity} namespaces="{NAMESPACE},other-namespace" '
            f"{secondary_type} {secondary_data} secondary-namespace-superset"
        )
        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.sign_with_key(secondary_key)
        self.assert_failed_with(self.verify_fixed_files(), "signature_verification_failed")
        self.assertFalse(self.receipt_path.exists())

    def test_mixed_registry_cannot_verify_with_secondary_non_ed25519_key(self) -> None:
        self.fixture.generate_reviewer()
        secondary_key, secondary_public = self.generate_secondary_key("rsa")
        secondary_type, secondary_data, *_ = secondary_public.split()
        self.write_mixed_registry(
            f'{self.fixture.identity} namespaces="{NAMESPACE}" '
            f"{secondary_type} {secondary_data} secondary-rsa"
        )
        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.sign_with_key(secondary_key)
        self.assert_failed_with(self.verify_fixed_files(), "signature_verification_failed")
        self.assertFalse(self.receipt_path.exists())

    def test_mixed_registry_primary_key_still_verifies_and_preserves_validity(self) -> None:
        self.fixture.generate_reviewer()
        _secondary_key, secondary_public = self.generate_secondary_key("ed25519")
        secondary_type, secondary_data, *_ = secondary_public.split()
        self.write_mixed_registry(
            f"{self.fixture.identity} {secondary_type} {secondary_data} secondary-unrestricted",
            constrained_primary=True,
        )
        module = self.load_gate_module()
        signers, _payload = module.load_signers()
        selected = [
            signer
            for signer in signers
            if signer.identity == self.fixture.identity
            and signer.fingerprint == self.fixture.key_fingerprint
        ]
        self.assertEqual(len(selected), 1)
        primary_type, primary_data, *_ = self.fixture.public_key.split()
        expected_minimal = (
            f'{self.fixture.identity} namespaces="{NAMESPACE}",'
            f'valid-after="20260801Z",valid-before="20991231Z" '
            f"{primary_type} {primary_data}\n"
        ).encode("ascii")
        self.assertEqual(
            getattr(selected[0], "minimal_registry_payload", b""),
            expected_minimal,
        )
        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.sign_with_key(self.fixture.private_key)
        verified = self.verify_fixed_files()
        self.assertEqual(
            verified.returncode,
            0,
            (verified.stdout + verified.stderr).decode(errors="replace"),
        )

    def test_same_identity_and_fingerprint_with_different_validity_is_ambiguous(self) -> None:
        self.fixture.generate_reviewer()
        key_type, key_data, *_ = self.fixture.public_key.split()
        lines = (
            f'{self.fixture.identity} namespaces="{NAMESPACE}",valid-after="20260801Z" '
            f"{key_type} {key_data} first",
            f'{self.fixture.identity} namespaces="{NAMESPACE}",valid-after="20991231Z" '
            f"{key_type} {key_data} second",
        )
        self.fixture.registry.write_text("\n".join(lines) + "\n", encoding="ascii")
        self.assert_failed_with(self.fixture.run("preflight"), "ambiguous_signer_registration")

    def test_same_identity_and_fingerprint_with_unrestricted_duplicate_is_ambiguous(self) -> None:
        self.fixture.generate_reviewer()
        key_type, key_data, *_ = self.fixture.public_key.split()
        lines = (
            f'{self.fixture.identity} namespaces="{NAMESPACE}" '
            f"{key_type} {key_data} qualified",
            f"{self.fixture.identity} {key_type} {key_data} unrestricted-duplicate",
        )
        self.fixture.registry.write_text("\n".join(lines) + "\n", encoding="ascii")
        self.assert_failed_with(self.fixture.run("preflight"), "ambiguous_signer_registration")

    def test_allowed_signers_accepts_openssh_multi_option_orders_for_fixed_identity(self) -> None:
        self.fixture.generate_reviewer()
        option_sets = (
            f'namespaces="{NAMESPACE}",valid-after="20260801Z",valid-before="20991231Z"',
            f'valid-before="20991231Z",namespaces="{NAMESPACE}",valid-after="20260801Z"',
        )
        for options in option_sets:
            with self.subTest(options=options):
                self.write_registry(
                    principals=self.fixture.identity,
                    options=options,
                )
                result = self.fixture.run("preflight")
                self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))

    def test_allowed_signers_rejects_forbidden_wrong_and_invalid_options(self) -> None:
        self.fixture.generate_reviewer()
        cases = (
            ('namespaces="moneyprinter-paid-generation-v1"', "forbidden_production_signing_namespace"),
            ('namespaces="some-other-namespace"', "missing_self_reviewer_key"),
            (f'namespaces="{NAMESPACE}",unsupported="value"', "invalid_allowed_signers"),
            (f'namespaces="{NAMESPACE}" valid-after="20260801Z"', "invalid_allowed_signers"),
        )
        for options, token in cases:
            with self.subTest(options=options):
                self.write_registry(options=options)
                self.assert_failed_with(self.fixture.run("preflight"), token)

    def test_allowed_signers_rejects_non_ed25519_and_unregistered_identity(self) -> None:
        self.fixture.generate_reviewer()
        rsa_key = self.fixture.root / "rsa_test_key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "rsa", "-b", "2048", "-N", "", "-f", str(rsa_key)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        self.write_registry(public_key=rsa_key.with_suffix(".pub").read_text(encoding="ascii"))
        self.assert_failed_with(self.fixture.run("preflight"), "missing_self_reviewer_key")

        self.write_registry()
        response = self.fixture.response(reviewer_identity="unregistered-reviewer")
        result, _ = self.fixture.canonicalize(response)
        self.assert_failed_with(result, "response_binding_mismatch")

    def test_paid_namespace_signature_cannot_unlock_v04(self) -> None:
        self.fixture.generate_reviewer()
        result, response = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        subprocess.run(
            [
                "ssh-keygen", "-Y", "sign", "-f", str(self.fixture.private_key),
                "-n", "moneyprinter-paid-generation-v1", str(response),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        self.assert_failed_with(self.verify_fixed_files(), "signature_verification_failed")
        self.assertFalse(self.receipt_path.exists())

    def test_canonicalize_and_verify_enforce_fixed_controlled_paths(self) -> None:
        self.fixture.generate_reviewer()
        draft = self.fixture.root / "draft.json"
        draft.write_bytes(canonical(self.fixture.response()))
        outside_output = self.fixture.root / "outside-response.json"
        self.assert_failed_with(
            self.fixture.run(
                "canonicalize-response", "--draft", str(draft), "--output", str(outside_output)
            ),
            "output_path_not_allowed",
        )
        self.assertFalse(outside_output.exists())
        request_path = self.fixture.v04 / "internal-originality-self-review-request-v04.json"
        request_before = request_path.read_bytes()
        self.assert_failed_with(
            self.fixture.run(
                "canonicalize-response", "--draft", str(draft), "--output", str(request_path)
            ),
            "output_path_not_allowed",
        )
        self.assertEqual(request_path.read_bytes(), request_before)

        self.prepare_signed_response()
        outside_response = self.fixture.root / RESPONSE_NAME
        shutil.copy2(self.response_path, outside_response)
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(outside_response),
                "--signature",
                str(self.signature_path),
                "--receipt",
                str(self.receipt_path),
            ),
            "response_path_not_allowed",
        )
        outside_receipt = self.fixture.root / RECEIPT_NAME
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(self.response_path),
                "--signature",
                str(self.signature_path),
                "--receipt",
                str(outside_receipt),
            ),
            "receipt_path_not_allowed",
        )
        self.assertFalse(outside_receipt.exists())
        outside_signature = self.fixture.root / SIGNATURE_NAME
        shutil.copy2(self.signature_path, outside_signature)
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(self.response_path),
                "--signature",
                str(outside_signature),
                "--receipt",
                str(self.receipt_path),
            ),
            "signature_path_not_allowed",
        )

    def test_uncontrolled_temporary_copy_root_is_rejected(self) -> None:
        self.fixture.generate_reviewer()
        bad_root = Path(tempfile.mkdtemp(prefix="not-an-approved-gate-root-")).resolve()
        try:
            bad_repo = bad_root / "MoneyPrinterTurbo"
            shutil.copytree(self.fixture.repo, bad_repo)
            bad_v04 = bad_repo / self.fixture.v04.relative_to(self.fixture.repo)
            result = subprocess.run(
                [sys.executable, str(bad_v04 / "internal-originality-self-review-gate-v04.py"), "preflight"],
                cwd=bad_v04,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assert_failed_with(result, "uncontrolled_v04_root")
        finally:
            shutil.rmtree(bad_root)

    def test_verify_rejects_noncanonical_response_and_nfc_collision(self) -> None:
        self.fixture.generate_reviewer()
        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.response_path.write_bytes(b" " + self.response_path.read_bytes())
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(self.response_path),
                "--signature",
                str(self.signature_path),
                "--receipt",
                str(self.receipt_path),
            ),
            "response_not_canonical_json",
        )

        draft = self.fixture.root / "nfc-collision.json"
        draft.write_bytes(b'{"\\u00e9":1,"e\\u0301":2}')
        self.assert_failed_with(
            self.fixture.run(
                "canonicalize-response", "--draft", str(draft), "--output", str(self.response_path)
            ),
            "invalid_json",
        )

    def test_canonical_encoding_error_is_structured(self) -> None:
        self.fixture.generate_reviewer()
        response = self.fixture.response(notes="SURROGATE")
        payload = json.dumps(response, ensure_ascii=True).replace("SURROGATE", "\\ud800").encode("ascii")
        draft = self.fixture.root / "surrogate.json"
        draft.write_bytes(payload)
        self.assert_failed_with(
            self.fixture.run(
                "canonicalize-response", "--draft", str(draft), "--output", str(self.response_path)
            ),
            "canonical_encoding_error",
        )

    def test_missing_field_and_fixed_response_bindings_are_rejected(self) -> None:
        self.fixture.generate_reviewer()
        missing = self.fixture.response()
        del missing["notes"]
        result, _ = self.fixture.canonicalize(missing)
        self.assert_failed_with(result, "invalid_response_fields")

        for field in (
            "request_sha256",
            "narration_sha256",
            "storyboard_sha256",
            "handoff_sha256",
        ):
            with self.subTest(field=field):
                result, _ = self.fixture.canonicalize(self.fixture.response(**{field: "0" * 64}))
                self.assert_failed_with(result, "response_binding_mismatch")

    def test_request_and_each_frozen_file_binding_are_rejected_when_changed(self) -> None:
        self.fixture.generate_reviewer()
        names = (
            "internal-originality-self-review-request-v04.json",
            "narration-v04-self-review.txt",
            "storyboard-v04-self-review.md",
            "internal-originality-self-review-handoff-v04.md",
        )
        for name in names:
            with self.subTest(name=name):
                path = self.fixture.v04 / name
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                result = self.fixture.run("preflight")
                expected = (
                    "request_binding_mismatch"
                    if name == "internal-originality-self-review-request-v04.json"
                    else "frozen_artifact_binding_mismatch"
                )
                self.assert_failed_with(result, expected)
                path.write_bytes(original)

    def test_time_lower_bound_timezone_and_rfc3339_are_enforced(self) -> None:
        self.fixture.generate_reviewer()
        cases = (
            ("2026-08-24T08:23:00+08:00", "reviewed_at_before_request"),
            ("2026-08-24T08:23:02", "invalid_reviewed_at"),
            ("2026-99-99T16:49:22+08:00", "invalid_reviewed_at"),
        )
        for reviewed_at, token in cases:
            with self.subTest(reviewed_at=reviewed_at):
                result, _ = self.fixture.canonicalize(self.fixture.response(reviewed_at=reviewed_at))
                self.assert_failed_with(result, token)

    def test_request_formal_response_signature_and_registry_size_limits(self) -> None:
        self.fixture.generate_reviewer()
        limit_plus_one = b"x" * (4 * 1024 * 1024 + 1)
        request = self.fixture.v04 / "internal-originality-self-review-request-v04.json"
        request.write_bytes(limit_plus_one)
        self.assert_failed_with(self.fixture.run("preflight"), "request_file_too_large")
        shutil.copy2(HERE / request.name, request)

        self.response_path.write_bytes(limit_plus_one)
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(self.response_path),
                "--signature",
                str(self.signature_path),
                "--receipt",
                str(self.receipt_path),
            ),
            "response_file_too_large",
        )

        result, _ = self.fixture.canonicalize()
        self.assertEqual(result.returncode, 0)
        self.signature_path.write_bytes(limit_plus_one)
        self.assert_failed_with(
            self.fixture.run(
                "verify",
                "--response",
                str(self.response_path),
                "--signature",
                str(self.signature_path),
                "--receipt",
                str(self.receipt_path),
            ),
            "signature_file_too_large",
        )

        self.fixture.registry.write_bytes(b"#" + b"x" * (1024 * 1024 + 1))
        self.assert_failed_with(self.fixture.run("preflight"), "allowed_signers_file_too_large")

    def test_same_verification_is_idempotent_across_seconds(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        arguments = (
            "verify",
            "--response",
            str(self.response_path),
            "--signature",
            str(self.signature_path),
            "--receipt",
            str(self.receipt_path),
        )
        first = self.fixture.run(*arguments)
        self.assertEqual(first.returncode, 0, (first.stdout + first.stderr).decode(errors="replace"))
        first_payload = self.receipt_path.read_bytes()
        first_time = json.loads(first_payload)["verified_at"]
        time.sleep(1.2)
        second = self.fixture.run(*arguments)
        self.assertEqual(second.returncode, 0, (second.stdout + second.stderr).decode(errors="replace"))
        self.assertEqual(self.receipt_path.read_bytes(), first_payload)
        self.assertEqual(json.loads(self.receipt_path.read_bytes())["verified_at"], first_time)

    def test_existing_receipt_with_different_security_field_is_rejected(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        arguments = (
            "verify",
            "--response",
            str(self.response_path),
            "--signature",
            str(self.signature_path),
            "--receipt",
            str(self.receipt_path),
        )
        first = self.fixture.run(*arguments)
        self.assertEqual(first.returncode, 0)
        receipt = json.loads(self.receipt_path.read_bytes())
        receipt["local_voice_test_unlocked"] = False
        changed = canonical(receipt)
        self.receipt_path.chmod(0o600)
        self.receipt_path.write_bytes(changed)
        self.assert_failed_with(self.fixture.run(*arguments), "receipt_target_conflict")
        self.assertEqual(self.receipt_path.read_bytes(), changed)

    def test_approved_receipt_unlocks_only_content_addressed_readonly_snapshot(self) -> None:
        self.fixture.generate_reviewer()
        original_narration = (self.fixture.v04 / "narration-v04-self-review.txt").read_bytes()
        self.prepare_signed_response()
        verified = self.fixture.run(
            "verify",
            "--response",
            str(self.response_path),
            "--signature",
            str(self.signature_path),
            "--receipt",
            str(self.receipt_path),
        )
        self.assertEqual(verified.returncode, 0, (verified.stdout + verified.stderr).decode(errors="replace"))
        receipt = json.loads(self.receipt_path.read_bytes())
        self.assertFalse(receipt["production_unlocked"])
        self.assertTrue(receipt["local_voice_test_unlocked"])
        self.assertEqual(receipt["local_voice_target"], "voice_brief_and_local_indextts")
        self.assertEqual(receipt["local_voice_input_root"], receipt["snapshot_path"])
        self.assertRegex(receipt["snapshot_path"], r"^internal-self-review-verified-snapshots/release-[0-9a-f]{64}$")
        snapshot = self.fixture.v04 / receipt["snapshot_path"]
        self.assertEqual((snapshot / "narration-v04-self-review.txt").read_bytes(), original_narration)
        self.assertTrue((snapshot / MANIFEST_NAME).is_file())
        self.assertEqual(stat.S_IMODE((snapshot / "narration-v04-self-review.txt").stat().st_mode) & stat.S_IWUSR, 0)
        snapshot_root = self.fixture.v04 / "internal-self-review-verified-snapshots"
        self.assertEqual(
            stat.S_IMODE(snapshot_root.stat().st_mode)
            & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH),
            0,
        )

        active = self.fixture.v04 / "narration-v04-self-review.txt"
        active.write_bytes(b"changed after approval")
        self.assertEqual((snapshot / "narration-v04-self-review.txt").read_bytes(), original_narration)

    def approved_release(self) -> tuple[dict[str, object], Path]:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        verified = self.verify_fixed_files()
        self.assertEqual(
            verified.returncode,
            0,
            (verified.stdout + verified.stderr).decode(errors="replace"),
        )
        receipt = json.loads(self.receipt_path.read_bytes())
        return receipt, self.fixture.v04 / str(receipt["snapshot_path"])

    def test_receipt_and_snapshot_exclude_credentials_and_test_private_key_bytes(self) -> None:
        _receipt, snapshot = self.approved_release()
        private_key_bytes = self.fixture.private_key.read_bytes()
        forbidden_fields = {
            "api_key", "authorization", "cookie", "credential", "passphrase",
            "password", "private_key", "secret", "seed", "token",
        }

        def assert_object_safe(value: object) -> None:
            if isinstance(value, dict):
                self.assertTrue(forbidden_fields.isdisjoint(value))
                for item in value.values():
                    assert_object_safe(item)
            elif isinstance(value, list):
                for item in value:
                    assert_object_safe(item)

        receipt_payload = self.receipt_path.read_bytes()
        self.assertNotIn(private_key_bytes, receipt_payload)
        assert_object_safe(json.loads(receipt_payload))
        for path in snapshot.iterdir():
            if not path.is_file():
                continue
            payload = path.read_bytes()
            self.assertNotIn(private_key_bytes, payload, path.name)
            if path.suffix == ".json":
                assert_object_safe(json.loads(payload))

    def expected_release_fixture(self) -> tuple[Path, dict[str, bytes], bytes]:
        response = json.loads(self.response_path.read_bytes())
        payloads: dict[str, tuple[str, bytes]] = {
            "internal-originality-self-review-request-v04.json": (
                "request",
                (self.fixture.v04 / "internal-originality-self-review-request-v04.json").read_bytes(),
            ),
            "internal-originality-self-review-allowed-signers": (
                "allowed_signers",
                self.fixture.registry.read_bytes(),
            ),
            RESPONSE_NAME: ("response", self.response_path.read_bytes()),
            SIGNATURE_NAME: ("signature", self.signature_path.read_bytes()),
            "narration-v04-self-review.txt": (
                "frozen_artifact",
                (self.fixture.v04 / "narration-v04-self-review.txt").read_bytes(),
            ),
            "storyboard-v04-self-review.md": (
                "frozen_artifact",
                (self.fixture.v04 / "storyboard-v04-self-review.md").read_bytes(),
            ),
            "internal-originality-self-review-handoff-v04.md": (
                "frozen_artifact",
                (self.fixture.v04 / "internal-originality-self-review-handoff-v04.md").read_bytes(),
            ),
        }
        manifest = {
            "content_id": "HC20260821-001",
            "files": {
                name: {
                    "bytes": len(payload),
                    "role": role,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                for name, (role, payload) in payloads.items()
            },
            "schema": "internal-originality-self-review-snapshot-manifest-v1",
            "version": "v04",
        }
        manifest_payload = canonical(manifest)
        manifest_sha256 = hashlib.sha256(manifest_payload).hexdigest()
        response_sha256 = hashlib.sha256(self.response_path.read_bytes()).hexdigest()
        review_id_sha256 = hashlib.sha256(str(response["review_id"]).encode("utf-8")).hexdigest()
        release_binding = canonical(
            {
                "manifest_sha256": manifest_sha256,
                "response_sha256": response_sha256,
                "review_id_sha256": review_id_sha256,
                "schema": "internal-originality-self-review-release-binding-v1",
            }
        )
        release_sha256 = hashlib.sha256(release_binding).hexdigest()
        release = self.fixture.v04 / "internal-self-review-verified-snapshots" / f"release-{release_sha256}"
        return release, {name: payload for name, (_role, payload) in payloads.items()}, manifest_payload

    def test_preexisting_writable_release_target_is_never_reused(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        release, payloads, manifest_payload = self.expected_release_fixture()
        release.mkdir(parents=True)
        for name, payload in payloads.items():
            (release / name).write_bytes(payload)
        (release / MANIFEST_NAME).write_bytes(manifest_payload)
        self.assertTrue(stat.S_IMODE(release.stat().st_mode) & stat.S_IWUSR)
        self.assert_failed_with(self.verify_fixed_files(), "snapshot_not_readonly")
        self.assertFalse(self.receipt_path.exists())

    def test_idempotent_verify_rejects_snapshot_made_writable(self) -> None:
        _receipt, snapshot = self.approved_release()
        target = snapshot / "narration-v04-self-review.txt"
        target.chmod(0o666)
        self.assert_failed_with(self.verify_fixed_files(), "snapshot_not_readonly")

    def test_writable_snapshot_root_rejects_idempotent_verify_and_consumer_revalidation(self) -> None:
        _receipt, _snapshot = self.approved_release()
        snapshot_root = self.fixture.v04 / "internal-self-review-verified-snapshots"
        snapshot_root.chmod(0o755)
        self.assert_failed_with(self.verify_fixed_files(), "snapshot_not_readonly")
        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "snapshot_not_readonly",
        )

    def test_valid_release_idempotency_and_consumer_revalidation_succeed(self) -> None:
        receipt, _snapshot = self.approved_release()
        original_receipt = self.receipt_path.read_bytes()
        second = self.verify_fixed_files()
        self.assertEqual(second.returncode, 0, (second.stdout + second.stderr).decode(errors="replace"))
        self.assertEqual(self.receipt_path.read_bytes(), original_receipt)
        self.assertTrue(receipt["requires_consumer_revalidation"])
        self.assertEqual(
            receipt["local_voice_input_policy"],
            "verified_snapshot_revalidate_on_local_voice_consume",
        )
        consumed = self.fixture.run("validate-local-voice-input")
        self.assertEqual(
            consumed.returncode,
            0,
            (consumed.stdout + consumed.stderr).decode(errors="replace"),
        )
        envelope = json.loads(consumed.stdout)
        self.assertEqual(consumed.stdout, canonical(envelope))
        self.assertEqual(envelope["schema"], "local-voice-input-authenticated-envelope-v1")
        self.assertEqual(envelope["target"], "voice_brief_and_local_indextts")
        self.assertNotIn("snapshot_path", envelope)
        self.assertEqual(
            base64.b64decode(envelope["narration_base64"], validate=True),
            (self.fixture.v04 / "narration-v04-self-review.txt").read_bytes(),
        )

    def test_fully_valid_attacker_key_chain_is_rejected_in_live_trust_context(self) -> None:
        receipt, _snapshot = self.approved_release()
        module = self.load_gate_module()
        plan = module._consumer_snapshot_plan(receipt)
        module.WORK_DIR = HERE
        module.REPO_ROOT = BASE.SOURCE_REPO
        with self.assertRaises(module.GateError) as caught:
            module.validate_consumer_authorization_chain(receipt, plan)
        self.assertEqual(caught.exception.code, "live_registry_binding_mismatch")

    def test_live_in_memory_signer_and_registry_require_exact_trust_anchors(self) -> None:
        self.fixture.generate_reviewer()
        module = self.load_live_gate_module()
        with self.assertRaises(module.GateError) as fingerprint_caught:
            module.validate_signer_trust(self.fixture.identity, self.fixture.key_fingerprint)
        self.assertEqual(
            fingerprint_caught.exception.code,
            "untrusted_signing_key_fingerprint",
        )
        with self.assertRaises(module.GateError) as registry_caught:
            module.load_signers(self.fixture.registry.read_bytes())
        self.assertEqual(registry_caught.exception.code, "live_registry_binding_mismatch")

    def test_authenticated_consumer_caches_narration_bytes_across_disk_replacement(self) -> None:
        _receipt, snapshot = self.approved_release()
        module = self.load_gate_module()
        consumer = getattr(module, "load_authenticated_local_voice_input", None)
        self.assertTrue(callable(consumer), "cached authenticated consumer API is required")
        authenticated = consumer()
        original = authenticated.narration_bytes
        envelope = json.loads(authenticated.envelope_payload)
        self.assertEqual(authenticated.envelope_payload, canonical(envelope))
        self.assertNotIn("snapshot_path", envelope)
        self.assertEqual(
            base64.b64decode(envelope["narration_base64"], validate=True),
            original,
        )

        snapshot_narration = snapshot / "narration-v04-self-review.txt"
        snapshot_narration.chmod(0o600)
        replacement = b"attacker replacement after successful validation\n"
        snapshot_narration.write_bytes(replacement)

        self.assertNotEqual(snapshot_narration.read_bytes(), original)
        self.assertEqual(authenticated.narration_bytes, original)
        self.assertEqual(
            base64.b64decode(envelope["narration_base64"], validate=True),
            original,
        )

    def test_consumer_revalidation_rejects_self_consistent_invalid_signature_chain(self) -> None:
        receipt, snapshot = self.approved_release()
        forged_signature = b"not-an-openssh-signature\n"
        manifest = json.loads((snapshot / MANIFEST_NAME).read_bytes())
        manifest["files"][SIGNATURE_NAME] = {
            "bytes": len(forged_signature),
            "role": "signature",
            "sha256": hashlib.sha256(forged_signature).hexdigest(),
        }
        manifest_payload = canonical(manifest)
        manifest_sha256 = hashlib.sha256(manifest_payload).hexdigest()
        release_binding = canonical(
            {
                "manifest_sha256": manifest_sha256,
                "response_sha256": receipt["response_sha256"],
                "review_id_sha256": hashlib.sha256(
                    str(receipt["review_id"]).encode("utf-8")
                ).hexdigest(),
                "schema": "internal-originality-self-review-release-binding-v1",
            }
        )
        release_sha256 = hashlib.sha256(release_binding).hexdigest()
        snapshot_root = self.fixture.v04 / "internal-self-review-verified-snapshots"
        forged_snapshot = snapshot_root / f"release-{release_sha256}"
        snapshot_root.chmod(0o700)
        forged_snapshot.mkdir()
        for source in snapshot.iterdir():
            if source.name == MANIFEST_NAME:
                payload = manifest_payload
            elif source.name == SIGNATURE_NAME:
                payload = forged_signature
            else:
                payload = source.read_bytes()
            target = forged_snapshot / source.name
            target.write_bytes(payload)
            target.chmod(0o444)
        forged_snapshot.chmod(0o555)
        snapshot_root.chmod(0o555)

        forged_receipt = dict(receipt)
        forged_receipt.update(
            {
                "local_voice_input_root": (
                    f"internal-self-review-verified-snapshots/release-{release_sha256}"
                ),
                "signature_sha256": hashlib.sha256(forged_signature).hexdigest(),
                "snapshot_manifest_sha256": manifest_sha256,
                "snapshot_path": (
                    f"internal-self-review-verified-snapshots/release-{release_sha256}"
                ),
                "snapshot_release_sha256": release_sha256,
            }
        )
        self.receipt_path.chmod(0o600)
        self.receipt_path.write_bytes(canonical(forged_receipt))
        self.receipt_path.chmod(0o444)

        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "signature_verification_failed",
        )

    def test_consumer_revalidation_rejects_changed_bytes(self) -> None:
        _receipt, snapshot = self.approved_release()
        target = snapshot / "narration-v04-self-review.txt"
        target.chmod(0o600)
        target.write_bytes(b"changed after receipt")
        self.assert_failed_with(self.fixture.run("validate-local-voice-input"), "snapshot_")

    def test_consumer_revalidation_rejects_writable_file_and_directory(self) -> None:
        _receipt, snapshot = self.approved_release()
        target = snapshot / "narration-v04-self-review.txt"
        target.chmod(0o666)
        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "snapshot_not_readonly",
        )
        target.chmod(0o444)
        snapshot.chmod(0o777)
        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "snapshot_not_readonly",
        )

    def test_consumer_revalidation_rejects_extra_entry(self) -> None:
        _receipt, snapshot = self.approved_release()
        snapshot.chmod(0o700)
        extra = snapshot / "extra.txt"
        extra.write_text("extra", encoding="utf-8")
        extra.chmod(0o444)
        snapshot.chmod(0o555)
        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "snapshot_entries_mismatch",
        )

    def test_consumer_revalidation_rejects_symbolic_and_hard_links(self) -> None:
        _receipt, snapshot = self.approved_release()
        snapshot.chmod(0o700)
        source = snapshot / "narration-v04-self-review.txt"
        symbolic = snapshot / "symbolic-link.txt"
        symbolic_created = False
        if os.name != "nt":
            try:
                os.symlink(source.name, symbolic)
                symbolic_created = True
            except PermissionError:
                pass
        if not symbolic_created:
            module = self.load_gate_module()
            symbolic.write_bytes(b"synthetic reparse probe")
            symbolic.chmod(0o444)
            snapshot.chmod(0o555)
            fake_reparse = types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o444,
                st_nlink=1,
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
            original_lstat = Path.lstat

            def report_reparse(path: Path) -> object:
                if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(symbolic)):
                    return fake_reparse
                return original_lstat(path)

            Path.lstat = report_reparse
            try:
                with self.assertRaises(module.GateError) as caught:
                    module.command_validate_local_voice_input(types.SimpleNamespace())
            finally:
                Path.lstat = original_lstat
            self.assertEqual(caught.exception.code, "snapshot_link_forbidden")
        if symbolic_created:
            snapshot.chmod(0o555)
            self.assert_failed_with(
                self.fixture.run("validate-local-voice-input"),
                "snapshot_link_forbidden",
            )
        snapshot.chmod(0o700)
        if symbolic_created:
            symbolic.unlink()
        elif symbolic.exists():
            symbolic.chmod(0o600)
            symbolic.unlink()
        hard = snapshot / "hard-link.txt"
        os.link(source, hard)
        snapshot.chmod(0o555)
        self.assert_failed_with(
            self.fixture.run("validate-local-voice-input"),
            "snapshot_multiple_hardlinks",
        )

    def test_snapshot_replacement_during_post_publish_validation_writes_no_receipt(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        module = self.load_gate_module()
        self.assertTrue(hasattr(module, "_read_snapshot_file_stable"))
        original_reader = module._read_snapshot_file_stable
        first_checked: list[Path] = []

        def replace_after_prior_check(path: Path) -> tuple[bytes, object]:
            result = original_reader(path)
            if not first_checked:
                first_checked.append(path)
            elif len(first_checked) == 1:
                prior = first_checked.pop()
                prior.chmod(0o600)
                prior.write_bytes(prior.read_bytes() + b"concurrent-change")
                first_checked.append(path)
            return result

        module._read_snapshot_file_stable = replace_after_prior_check
        arguments = types.SimpleNamespace(
            response=str(self.response_path),
            signature=str(self.signature_path),
            receipt=str(self.receipt_path),
        )
        try:
            with self.assertRaises(module.GateError) as caught:
                module.command_verify(arguments)
        finally:
            module._read_snapshot_file_stable = original_reader
        self.assertIn(caught.exception.code, {"snapshot_changed_during_validation", "snapshot_not_readonly"})
        self.assertFalse(self.receipt_path.exists())

    def test_snapshot_root_metadata_change_during_final_validation_writes_no_receipt(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        module = self.load_gate_module()
        self.assertTrue(hasattr(module, "_read_snapshot_file_stable"))
        original_reader = module._read_snapshot_file_stable
        snapshot_root = self.fixture.v04 / "internal-self-review-verified-snapshots"
        changed = False

        def change_root_metadata(path: Path) -> tuple[bytes, object]:
            nonlocal changed
            result = original_reader(path)
            if not changed:
                os.utime(snapshot_root, None)
                changed = True
            return result

        module._read_snapshot_file_stable = change_root_metadata
        arguments = types.SimpleNamespace(
            response=str(self.response_path),
            signature=str(self.signature_path),
            receipt=str(self.receipt_path),
        )
        try:
            with self.assertRaises(module.GateError) as caught:
                module.command_verify(arguments)
        finally:
            module._read_snapshot_file_stable = original_reader
        self.assertEqual(caught.exception.code, "snapshot_changed_during_validation")
        self.assertFalse(self.receipt_path.exists())

    def test_post_verification_active_input_replacement_cannot_write_receipt(self) -> None:
        self.fixture.generate_reviewer()
        self.prepare_signed_response()
        module = self.load_gate_module()
        storyboard = self.fixture.v04 / "storyboard-v04-self-review.md"

        def mutate_during_verification(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            storyboard.write_bytes(storyboard.read_bytes() + b"changed-during-verify")
            return subprocess.CompletedProcess(args, 0, b"Good signature", b"")

        original_run = subprocess.run
        module.subprocess.run = mutate_during_verification
        arguments = types.SimpleNamespace(
            response=str(self.response_path),
            signature=str(self.signature_path),
            receipt=str(self.receipt_path),
        )
        try:
            with self.assertRaises(module.GateError) as caught:
                module.command_verify(arguments)
        finally:
            module.subprocess.run = original_run
        self.assertEqual(caught.exception.code, "active_input_changed_after_verification")
        self.assertFalse(self.receipt_path.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
