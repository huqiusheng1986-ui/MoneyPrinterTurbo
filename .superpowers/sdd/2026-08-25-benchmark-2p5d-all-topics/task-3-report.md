# Task 3 report — authorized local voice assets

## Status

Implemented a local-only, versioned voice-asset manifest, resolver/preflight,
narration job contract, output-QA receipt contract, and a preflight CLI. No
WAV file, external WeChat path, raw voice byte string, network request, cloud
API call, or generation runtime was added.

## Delivered

- `09_泛健康日更/benchmark/authorized-voice-manifest-v1.json` records the
  approved authorization basis, user selection date/status, selected
  IndexTTS-2.5/take05, transcript, provided take05 and audition hashes,
  explicit GPT-SoVITS-v2ProPlus denial, audio defaults, and the constrained
  take04 backup policy.
- `app/services/authorized_voice.py` rejects traversal, absent/non-regular or
  symlinked references, hash mismatches, non-PCM-WAV probes, and any denied or
  unselected engine. It requires an explicit local root and calls only local
  `ffprobe` (or an injected test probe).
- Narration jobs bind the exact script SHA-256 and exact manifest-byte
  SHA-256. As no safely callable local IndexTTS adapter is implemented, every
  job is deliberately `manual_required`, `blocked: true`, and includes a
  no-substitution TODO.
- `09_泛健康日更/scripts/voice_preflight.py` emits only non-sensitive job
  identifiers and hashes; it never prints source paths or audio bytes.
- Output QA receipts bind duration, 48 kHz mono, -19 LUFS, -2 dBTP, duration
  factor 1.0, engine, script/manifest hashes, and source provenance.

## Verification and self-review

- TDD red observed first for the missing service module and then for the
  missing CLI; both focused contracts are green after implementation.
- Review I1 remediation: `ValidatedVoiceManifest` reads the manifest exactly
  once into frozen bytes; parsing, validation, SHA-256, reference preflight,
  and job binding reuse that same snapshot. A regression test replaces the
  on-disk manifest after the first read and proves the job stays bound to the
  original bytes and no second read occurs.
- `uv run pytest test/services/test_authorized_voice.py -q` — 12 passed.
- `uv run ruff check app/services/authorized_voice.py test/services/test_authorized_voice.py 09_泛健康日更/scripts/voice_preflight.py` — clean.
- `git diff --check` — clean.
- Reviewed the public CLI payload and manifest: neither stores nor prints raw
  voice bytes or an external source path; the runtime flag cannot manufacture a
  ready status; take04 cannot be selected absent both an allowed recorded
  reason and its own SHA-256.

## Remaining constraint

The supplied facts do not include a SHA-256 for `take04`. The manifest records
the allowed fallback policy but leaves its hash `null`; preflight consequently
blocks take04 until the user provides a verified hash. This is intentional
fail-closed behavior, not a substitution or a fabricated asset assertion.
