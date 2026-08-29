# HC20260821-001 v04 内部原创性自审门禁技术规格

## 目标与非目标

本门禁在制作方胡秋生完成真实内部自审后，用 canonical JSON、OpenSSH Ed25519 detached signature 和只读内容寻址快照固定结论。它不声称独立外审，不进行医学审核，不授权广义生产，不调用网络、付费 API、IndexTTS 或任何生成服务。

## 固定输入与当前登记册

| 文件 | 字节数 | SHA-256 | 绑定性质 |
|---|---:|---|---|
| `internal-originality-self-review-request-v04.json` | 1465 | `22c1037f1b9fc5e751be6736aead40a4b9c5a5649b2c48023861859ceeb16426` | 门禁硬绑定 |
| `narration-v04-self-review.txt` | 861 | `0607af00bf01a875ae9fa53b8564572fbd78fa46b6608ce9e239be6b5874849e` | 门禁硬绑定，与 v03 源字节相同 |
| `storyboard-v04-self-review.md` | 3689 | `659ca99fabbaeb2903ba5f8dce507cb67b2b3e1214f329363e9565dc90a7a4b7` | 门禁硬绑定，与 v03 源字节相同 |
| `internal-originality-self-review-handoff-v04.md` | 4270 | `f1b34bdae5b24e43b452e90253401964e1f9a3e9732c5b41ad4c1144d9d791a3` | 门禁硬绑定 |
| `internal-originality-self-review-response-v04.template.json` | 1368 | `15bcfcc63f3f5c61bfc56ae74e24a8328ad216d63bb82fab7ecb60ecc104f54e` | 交付模板，不是正式响应 |
| `internal-originality-self-review-allowed-signers` | 155 | `98c653a4c5e44bd831741bbbf354a4a7f2bd773c4267cacaca0f7e1a454af4f5` | 当前公钥登记册；验证时快照其实际字节 |

当前公钥指纹硬绑定为 `SHA256:FfNeceoe/rlIHNwiOjo/7oE6r2VnpS7O3O2fUoImmJI`，活跃登记册精确字节硬绑定为 SHA-256 `98c653a4c5e44bd831741bbbf354a4a7f2bd773c4267cacaca0f7e1a454af4f5`。登记身份只能是 `hu-qiusheng`。只有根路径已经通过受控根校验，而且位于系统临时目录直属的 `mpt-originality-self-review-gate-v04-*\MoneyPrinterTurbo` fixture 中时，才允许一次性测试公钥和测试登记册；活跃根和活跃内存载荷一律不得替换这两个信任锚。

## Schema 和签名边界

- 请求：`internal-originality-self-review-request-v1`。
- 响应：`internal-originality-self-review-response-v1`。
- 回执：`internal-originality-self-review-verification-receipt-v1`。
- 快照清单：`internal-originality-self-review-snapshot-manifest-v1`。
- 发布绑定：`internal-originality-self-review-release-binding-v1`。
- 签名算法：OpenSSH Ed25519 detached signature。
- 唯一允许 namespace：`moneyprinter-internal-originality-self-review-v1`。
- `moneyprinter-paid-generation-v1` 在登记册中被显式拒绝，用该 namespace 签出的响应也无法通过验签。

## 响应字段

顶层字段必须且只能是：

`conflict_of_interest_disclosed`, `content_id`, `decision`, `handoff_sha256`, `independence_waived`, `independent_from_production`, `limitations`, `local_voice_target_acknowledged`, `narration_sha256`, `notes`, `policy_change_acknowledged`, `request_sha256`, `review_id`, `review_mode`, `reviewed_all_frozen_artifacts`, `reviewed_at`, `reviewer_identity`, `reviewer_name`, `reviewer_role`, `schema`, `scope`, `signature_algorithm`, `signature_file`, `signing_key_fingerprint`, `signing_namespace`, `storyboard_sha256`, `version`。

只允许填写五个值：`decision`、`notes`、`review_id`、`reviewed_at`、`signing_key_fingerprint`。其余字段全部固定。`decision` 只能是 `approved`、`changes_required` 或 `rejected`；三种结论的 `notes` 都必须非空。`review_id` 必须是 UUID；`reviewed_at` 必须是带时区 RFC3339，不得早于请求时间，也不得比验证时刻晚五分钟以上。

固定披露值为：

- `review_mode="internal_self_review"`
- `independent_from_production=false`
- `independence_waived=true`
- `conflict_of_interest_disclosed=true`
- `reviewer_identity="hu-qiusheng"`
- `reviewer_name="胡秋生"`
- `reviewer_role="producer_self_reviewer"`
- `policy_change_acknowledged=true`
- `local_voice_target_acknowledged=true`
- `limitations="本记录属于制作方内部自审，不构成独立外审，也不能证明外部原创性。"`

## 回执字段和放行规则

回执字段必须且只能是：

`allowed_signers_sha256`, `content_id`, `decision`, `handoff_sha256`, `local_voice_input_policy`, `local_voice_input_root`, `local_voice_target`, `local_voice_test_unlocked`, `narration_sha256`, `production_unlocked`, `request_sha256`, `requires_consumer_revalidation`, `response_sha256`, `review_id`, `reviewer_identity`, `schema`, `signature_sha256`, `signing_key_fingerprint`, `signing_namespace`, `snapshot_manifest_sha256`, `snapshot_path`, `snapshot_release_sha256`, `storyboard_sha256`, `verified_at`, `version`。

所有有效回执都固定 `production_unlocked=false`。只有 `decision=approved`、响应为严格 canonical JSON、专用 namespace 签名有效、请求与三份冻结材料字节未变、登记册复核通过且快照完整时，才设置 `local_voice_test_unlocked=true`。目标固定为 `voice_brief_and_local_indextts`，消费策略固定为 `verified_snapshot_revalidate_on_local_voice_consume`。

`changes_required` 和 `rejected` 仍会形成签名绑定的锁定记录，但 `local_voice_test_unlocked=false`、`local_voice_input_root=null`，不能被本地样音消费。

## 快照规则

快照根固定为 `internal-self-review-verified-snapshots`，发布目录固定为 `release-<snapshot_release_sha256>`。快照包含请求、实际登记册、正式响应、签名、三份冻结材料和 canonical manifest。发布绑定同时纳入 manifest SHA-256、响应 SHA-256 和 review ID SHA-256。

首次发布使用同目录原子替换；目标预存即拒绝，不覆盖、不修复。快照根、发布目录和文件均不得有写位；不得是符号链接或 Windows 重解析点；文件必须是单硬链接的普通文件；目录项必须精确匹配。稳定读取、发布后全量复核、TOCTOU 身份复核、只读幂等和每次消费前重验均保留 v03 已审计控制。

消费校验会从一次稳定读取所得的快照计划中取得旁白字节，在同一次调用内完成登记册信任锚、响应、签名、回执和快照复核，然后把这份已经认证并缓存的精确字节放入消费信封。校验成功后即使磁盘文件被替换，调用者所得字节也不会重新从路径读取；后续 IndexTTS 不得打开 `snapshot_path` 或任何活跃旁白路径。

消费信封 schema 固定为 `local-voice-input-authenticated-envelope-v1`，字段必须且只能是：

`allowed_signers_sha256`, `content_id`, `narration_base64`, `narration_bytes`, `narration_sha256`, `receipt_sha256`, `request_sha256`, `response_sha256`, `review_id`, `schema`, `signature_sha256`, `signing_key_fingerprint`, `snapshot_manifest_sha256`, `snapshot_release_sha256`, `target`, `version`。

信封是带结尾 LF 的 canonical JSON；`narration_base64` 是同一次授权链复核中缓存的精确旁白字节。信封不含 `snapshot_path` 或其他消费路径。

## CLI

- `preflight`：只检查受控根、固定请求/材料和合格公钥登记。成功输出 `preflight_ok`，不表示内容通过。
- `canonicalize-response --draft <path> --output <fixed-response-path>`：严格读取草稿，只能写固定正式响应路径。
- `verify --response <fixed-response-path> --signature <fixed-signature-path> --receipt <fixed-receipt-path>`：验签、发布或幂等重验快照，最后写固定回执。
- `validate-local-voice-input`：仅对 approved 的本地 IndexTTS 样音输入做每次消费前复核，成功向 stdout 输出上述 canonical 消费信封。调用端必须使用信封内的 `narration_base64`，不得在成功后重开快照路径。
- `load_authenticated_local_voice_input()`：同进程消费者入口；返回 `AuthenticatedLocalVoiceInput`，其中 `narration_bytes` 与 `envelope_payload` 来自同一次复核所缓存的认证字节，供未来本地 IndexTTS 直接消费。
- `validate-production-input`：无条件失败，输出 `broad_production_not_authorized`。

## 失败边界

所有错误均以非零状态失败关闭，并且不得产生或更改回执。边界包括：

- 根与路径：`uncontrolled_v04_root`、`*_path_not_allowed`、`unsafe_cleanup_target`、`temporary_output_exists`。
- 文件与 JSON：`*_file_not_found`、`*_file_unreadable`、`*_file_too_large`、`invalid_json`、`canonical_encoding_error`、`request_not_canonical_json`、`response_not_canonical_json`、`invalid_response_type`、`invalid_response_fields`、`placeholder_value`。
- 绑定与响应：`request_binding_mismatch`、`frozen_artifact_binding_mismatch`、`response_binding_mismatch`、`invalid_decision`、`invalid_notes`、`notes_required`、`invalid_review_id`、`invalid_reviewed_at`、`reviewed_at_before_request`、`reviewed_at_too_far_in_future`。
- 登记与验签：`invalid_allowed_signers`、`missing_self_reviewer_key`、`self_reviewer_identity_required`、`ambiguous_signer_registration`、`reviewer_not_registered`、`signing_key_fingerprint_mismatch`、`invalid_signing_key_fingerprint`、`untrusted_signing_key_fingerprint`、`live_registry_binding_mismatch`、`forbidden_production_signing_namespace`、`ssh_keygen_not_found`、`signature_verification_failed`。
- 快照：`snapshot_target_preexists`、`snapshot_missing`、`snapshot_path_not_allowed`、`snapshot_entries_mismatch`、`snapshot_link_forbidden`、`snapshot_entry_not_regular`、`snapshot_multiple_hardlinks`、`snapshot_not_readonly`、`snapshot_unreadable`、`snapshot_file_unreadable`、`snapshot_file_too_large`、`snapshot_bytes_mismatch`、`snapshot_manifest_hash_mismatch`、`invalid_snapshot_manifest`、`snapshot_receipt_binding_mismatch`、`snapshot_release_binding_mismatch`、`snapshot_changed_during_validation`、`active_input_changed_after_verification`、`snapshot_write_failed`。
- 回执与消费：`invalid_receipt`、`invalid_receipt_time`、`receipt_authorization_binding_mismatch`、`receipt_target_conflict`、`receipt_write_failed`、`local_voice_input_not_authorized`、`broad_production_not_authorized`。消费信封使用既有 `canonical_encoding_error` 失败边界，不另设路径回退。

## 凭证排除

源目录、回执 JSON 和快照 JSON 不得包含 `private_key`、`password`、`passphrase`、`seed`、`secret`、`token`、`cookie`、`api_key`、`authorization` 或 `credential` 形状字段。测试私钥只位于系统临时目录，测试完成后安全清理，且其精确字节不得出现在回执或快照中。
