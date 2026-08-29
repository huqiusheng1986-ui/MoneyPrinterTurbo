# HC20260821-001 v04 胡秋生内部自审门禁设计

状态：已批准，批准日期 2026-08-24。

## 目标

为公开题面“下班后明明很累，却还想再拥有一点自己的时间”建立一个明确、可验签、失败关闭的制作方内部原创自审门。该门禁承认审核人胡秋生同时是制作方，不声称外部审核或独立性，只在真实内容结论为 `approved`、签名有效且冻结材料完整时，允许消费同一只读快照进行本地 IndexTTS 样音测试。

## 已核实事实

- v03 是独立外审流程，当前没有独立审核人公钥、正式响应、签名或验签回执；其真实状态仍是等待外审。
- v03 的 12 项基础测试与 32 项加固测试在本设计前共 44/44 通过。
- v03 固定材料如下，v04 必须复制这些精确字节，不能引用可变的活跃文件：

| v03 材料 | 字节数 | SHA-256 |
|---|---:|---|
| `narration-v03-review.txt` | 861 | `0607af00bf01a875ae9fa53b8564572fbd78fa46b6608ce9e239be6b5874849e` |
| `storyboard-v03-review.md` | 3689 | `659ca99fabbaeb2903ba5f8dce507cb67b2b3e1214f329363e9565dc90a7a4b7` |
| `originality-review-handoff-v03.md` | 4343 | `c6096a82b98cfcdc42656e2443475424aaeabae0d80468204f6c1befce55ea3a` |
| `external-originality-review-request-v03.json` | 1344 | `c69880dbc7f106dcc412ac0179501a2b172f705e412b84bc9156025d830169f9` |

- 项目根 `manifest.json` 当前绑定的公开题面是“饭后状态的3个观察点”，与本门禁题面不同；既有付费配音批准也绑定另一份旁白哈希。因此 v04 不得更新活动批次、复用旧付费批准或宣称整个 `HC20260821-001` 正式生产已获授权。
- 本条内容按现有声明属于 `general_wellness_uncredentialed` 的非医疗生活观察。v04 不是医学审核，也不能替代未来可能适用的医学审核、最终 QA 或平台发布确认。

## 审核政策

响应必须同时固定并验签以下事实：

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

“同意修改审核政策”与“本条内容审核通过”是两个不同事实。请求文件只记录前者，不得自动产生 `decision=approved`。响应中的 `decision` 仍只能由胡秋生在阅读全部冻结材料后选择 `approved`、`changes_required` 或 `rejected`；三种结论都必须有非空 `notes`，说明判断依据或修改意见。

## 签名边界

- 签名算法固定为 OpenSSH Ed25519 detached signature。
- namespace 固定为 `moneyprinter-internal-originality-self-review-v1`。
- 允许复用胡秋生现有的 Ed25519 公钥，但只在上述新 namespace 下登记与验签。
- `moneyprinter-paid-generation-v1` 签出的同一响应必须验签失败；新 namespace 不能被付费授权流程接受。
- v04 只保存公钥登记，不保存私钥、口令、seed、API key、cookie、token 或其他凭证。
- 复用同一密钥降低角色隔离强度；新 namespace 只解决跨用途签名重放，不能把胡秋生变成独立审核人。

## 放行语义

任何有效回执都必须固定 `production_unlocked=false`，防止内部自审被解释为正式生产授权。

仅当全部条件同时成立时，回执才可设置 `local_voice_test_unlocked=true`：

1. `decision=approved`；
2. 响应为 canonical JSON 且字段精确；
3. 新 namespace 下的 Ed25519 签名有效；
4. 请求、旁白、分镜、内部自审交接单与登记册的精确字节再次核对通过；
5. 已创建并完整复核内容寻址、只读、无链接、单硬链接的发布快照。

放行目标固定为 `voice_brief_and_local_indextts`。`changes_required`、`rejected`、缺失/错误签名、材料变化或快照变化均保持本地样音锁定。

CLI 必须提供：

- `preflight`：只检查固定输入与胡秋生内部自审公钥登记；成功不代表内容通过。
- `canonicalize-response`：校验并规范化真实自审响应。
- `verify`：验签、生成只读快照及回执。
- `validate-local-voice-input`：每次本地 IndexTTS 消费前重新验证获准快照。
- `validate-production-input`：固定失败并输出 `broad_production_not_authorized`，防止误用。

## v04 文件集

目录：`09_泛健康日更/work/HC20260821-001/review_pending/v04/`

- `internal-originality-self-review-gate-v04.py`
- `internal-originality-self-review-gate-spec-v04.md`
- `internal-originality-self-review-request-v04.json`
- `internal-originality-self-review-response-v04.template.json`
- `internal-originality-self-review-handoff-v04.md`
- `internal-originality-self-review-allowed-signers`
- `narration-v04-self-review.txt`
- `storyboard-v04-self-review.md`
- `胡秋生内部自审操作说明-v04.md`
- `test-internal-originality-self-review-gate-v04.py`
- `test-internal-originality-self-review-gate-v04-hardening.py`

正式响应、签名、回执和发布快照不在本次“建立门禁”时生成。只有胡秋生完成实际内容审阅并明确给出结论后，才进入签名步骤。

## 完整性与失败关闭要求

- v04 使用独立文件名、schema、namespace、回执和快照根；不能接受或覆盖 v03 制品。
- v03 上述固定材料、门禁代码、规格和两套测试必须保持字节不变，并重新运行 44 项回归。
- 请求与响应都只接受精确字段集、唯一 JSON 键、有限数字和固定路径；占位符、额外字段、缺失字段、超限文件一律拒绝。
- 正式响应、签名、回执的目标路径必须固定；不得通过调用参数写到任意路径。
- 快照发布沿用 v03 已审计的原子发布、只读、内容寻址、目录身份、链接/重解析点、硬链接数、稳定读取、幂等和消费前复核控制。
- 测试私钥只能位于系统临时目录，测试结束必须验证清理目标后删除；项目目录内不得留下测试密钥、正式响应、签名、回执或快照。

## 验收标准

- 新测试先在 v04 门禁缺失时按预期失败，再由最小实现变绿。
- v04 正向临时密钥流程可以生成 `approved` 的内部自审回执和只读快照，并且只有 `validate-local-voice-input` 成功。
- 用相同测试密钥在 `moneyprinter-paid-generation-v1` namespace 下签名不能通过 v04 验签。
- 政策确认不能代替内容结论；`changes_required` 与 `rejected` 即使验签有效也不能放行本地样音。
- v04 的 broad production 验证固定失败；不调用网络、付费 API、IndexTTS 或其他生成服务。
- v03 44/44 回归与 v04 全套测试都通过，且真实 v04 仅 `preflight` 成功、内容门仍因没有正式签名回执而锁定。

