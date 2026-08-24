# SDD ledger — plan: docs/superpowers/plans/2026-08-24-benchmark-health-card-replica.md

## Preflight interface scan

| Tasks | Producer → consumer | Finding |
|---|---|---|
| 1 → 2 | `BenchmarkTopic` → rewrite brief | Clean; Task 2 consumes the immutable selected topic. |
| 2 → 4 | `RewriteBrief` → renderer/episode CLI | Verified; Task 4 revalidates the Task 2 approval boundary before rendering. |
| 3 → 5 | sanitized wx import → orchestration/originality | Verified; Task 3 emits only canonical 12-codepoint source fingerprints and Task 5 exact-validates and consumes them. |
| 4 → 5 | rendered artifacts → orchestrator/review pack | Verified; Task 5 hashes and audits Task 4 outputs. |
| 1 → 5 | ranked safe catalog → sample selection | Verified; Task 5 re-checks red-risk exclusion before selection. |
| Task 1 | catalog | Verified; public metadata only and explicit media URL rejection agree. |
| Task 2 | rewrite/evidence gates | Verified; originality and medical gates are fail-closed. |
| Task 3 | sanitized wx adapter | Verified; raw descriptions are discarded and represented only by bounded canonical 12-gram SHA-256 sets. |
| Task 4 | renderer/audio assembly | Verified; approval is revalidated and optional audio fallback does not weaken rendering requirements. |
| Task 5 | orchestration/sample | Verified; the real sample is idempotent, pending-only, unpublished and contains no MP4. |

Preflight ruling: the public count visible on the account page is treated as a generic `public_metric`, not asserted to be plays, likes or any other specific platform metric; ranking is deterministic but the metric meaning remains disclosed. Cost if wrong: sample ordering may not correspond to true engagement, but no medical or publishing gate is weakened.

Task 1: fix round 1/5 (1 addressed, 1 open; commits 8163b48..9482036)
Task 1: fix round 2/5 (1 addressed, 0 open; commits 9482036..04da609)
Task 1: complete (commits b4c4f38..04da609, review clean)

Task 2: Ruling: offline software cannot authenticate a human reviewer or semantically prove that a passage supports a medical claim; the enforceable contract is source snapshot/hash/claim binding/check metadata plus a mandatory human medical-review gate. Cost if wrong: a dishonest or careless reviewer can approve weak evidence, so the final review remains a human responsibility and the system must not represent traceability as medical truth.
Task 2: fix round 1/5 (caller risk flag trust addressed; 5 findings remained; commits df2493d..8d62f5d)
Task 2: fix round 2/5 (most bypasses addressed; 3 blockers remained; commits 8d62f5d..6a0b22f)
Task 2: fix round 3/5 (all blockers addressed; commits 6a0b22f..d95eed1)
Task 2: complete (commits 04da609..d95eed1, review clean)

Task 3: fix round 1/5 (4 findings addressed, UNC/reparse/duplicate semantics remained; commits 9674f3c..f369cde)
Task 3: fix round 2/5 (UNC/reparse/comments addressed, deterministic equal-time merge remained; commits f369cde..caa2784)
Task 3: fix round 3/5 (deterministic merge addressed; commits caa2784..e0f21b2)
Task 3: previous closeout (commits 3d22971..e0f21b2; reopened by final branch audit)

Task 4: Ruling: audio approval manifests are auditable local governance records, not cryptographic attestations from a rights authority. Cost if wrong: a dishonest approver can misstate provenance; the pipeline mitigates byte substitution and audit tampering but cannot establish legal ownership independently.
Task 4: fix round 1/5 (core audio/atomic/draft issues addressed; idempotent nested receipt binding remained; commits 0754721..a0f7169)
Task 4: fix round 2/5 (nested receipt cross-binding and corrupt metadata handling addressed; commits a0f7169..c5ad834)
Task 4: previous closeout (commits e0f21b2..c5ad834; reopened by final branch audit)

Task 5: Ruling: the controller may assemble an evidence-backed pending review pack but may not impersonate a human medical approver. Real sample rendering waits for explicit user/human approval; tests may use clearly synthetic approved fixtures. Cost if wrong: delivery pauses at the medical gate, but unsafe health claims are not rendered as approved content.
Task 5: fix round 1/5 (approval transition, review-pack integrity, corrected evidence and originality audit addressed; commits 5fa576c..f499d90)
Task 5: fix round 2/5 (closed nested schemas and immutable pending pack/manifest provenance addressed; commits f499d90..ec3ff50)
Task 5: fix round 3/5 (four canonical pending artifacts and external approval anchors addressed; commits ec3ff50..1b08877)
Task 5: previous closeout (commits 5fa576c..1b08877; reopened by final branch audit)

Final branch audit: fix round 1/5 (renderer approved-boundary revalidation, wx description non-retention/hash comparison, and five importer F841 findings addressed; 215 benchmark tests passed)
Final branch audit: fix round 2/5 (normalized 12-gram wx containment, exact exchange validation and hash-only originality receipts completed; 226 benchmark tests passed, 1 skipped; 284 health/video/BGM tests plus 70 subtests passed; external re-review approved the code and safety boundaries)
