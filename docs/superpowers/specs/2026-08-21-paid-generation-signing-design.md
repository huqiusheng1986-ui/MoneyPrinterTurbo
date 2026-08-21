# HC20260821-001 外部签名与付费语音自动生成设计

日期：2026-08-21  
状态：已获用户逐节批准，待实施计划  
批准人：胡秋生

## 1. 背景与目标

MoneyPrinterTurbo 需要为泛健康内容 `HC20260821-001 / v01` 统筹三版语音样音：HeyGen Starfish、CosyVoice，以及此前口头称为 Voicebox、现按完整名称登记为 VoxCPM2 Personal Voice。HeyGen 是外部付费服务，CosyVoice 与 VoxCPM2 Personal Voice 是本机服务。

本设计补建一个外部签名流程，使程序在没有签名能力的前提下，只能执行由胡秋生明确签署的、内容不可变且金额受限的付费请求。一次有效签名完成后，预检、HeyGen 生成、音频下载、校验、归档以及本机两版样音的生成可以自动继续；程序重启或下载失败不应重复要求授权。

本次已有业务授权语义为：

> 批准为 HC20260821-001 使用 HeyGen Starfish、CosyVoice 和 VoxCPM2 Personal Voice 各生成一版样音；批准人：胡秋生；时间：2026-08-21；总费用上限：1元。

这句业务授权不能代替密码学签名。真实付费调用前，仍须对机器生成的不可变授权请求执行一次 OpenSSH Ed25519 签名。

## 2. 已核实事实、约束与非目标

### 2.1 已核实事实

- HeyGen API Key 已在 Windows 桌面用户环境中配置，并已通过只读的声音列表接口验证可用。
- 已选 HeyGen 音色为 `BOB - Voice 1`，Voice ID 为 `dMkR1XwIkarpNqWUJLnX`。
- HeyGen Starfish 生成接口为 `POST https://api.heygen.com/v3/voices/speech`，成功响应可返回音频地址、时长、请求 ID 和时间戳数据。
- HeyGen 当前公开的 Starfish 自助 API 标价为 `$0.000667/秒`。
- Starfish Generate Speech 公开接口文档没有声明支持 `Idempotency-Key`。因此，不能把网络超时后的自动重发描述为安全幂等操作。
- Windows OpenSSH 的 `ssh-keygen.exe` 在本机可用。
- 仓库当前没有可用的生产签名注册表、防重放账本或 HeyGen Starfish 付费执行器；这些需要补建。

官方参考：

- [Generate Speech API](https://developers.heygen.com/reference/generate-speech)
- [Starfish TTS 指南](https://developers.heygen.com/docs/voices/speech)
- [HeyGen API Pricing](https://developers.heygen.com/docs/pricing)
- [List Voices API](https://developers.heygen.com/reference/list-voices)

### 2.2 约束

- HeyGen API Key、SSH 私钥和私钥口令不得写入仓库、任务产物、日志或异常文本。
- 付费请求的人民币 1 元上限由本地闸门执行；HeyGen TTS 请求本身没有服务端单次金额上限参数。
- 实际计费时长只在生成完成后返回，所以本地只能在调用前做保守估算，不能承诺服务端绝对不会因价格、汇率或计费口径变化而超过 1 元。
- 任何可能已发送但没有收到响应的 POST 都必须按“结果未知”处理，禁止自动重发。

### 2.3 非目标

- 不把私钥托管给 MoneyPrinterTurbo。
- 不让 API Key 参与签名，也不把 API Key 写入签名请求。
- 不自动绕过签名口令，不使用无口令私钥或长期缓存的 ssh-agent 授权。
- 不将本设计扩展成通用云支付平台或多人审批系统。
- 不在自动化测试中产生任何真实费用。

## 3. 总体架构

```text
MoneyPrinterTurbo
  -> 生成不可变授权请求
  -> OpenSSH 外部签名（用户输入一次私钥口令）
  -> 公钥验签 + 费用闸门 + 本机预检
  -> 防重放账本原子预占
  -> HeyGen Starfish 单次 POST
  -> 保存响应、下载音频、SHA-256 校验
  -> 运行 CosyVoice 与 VoxCPM2 Personal Voice 本机任务
  -> 写回 HC20260821-001 生产状态和审计结果
```

系统分为四个独立组件：

1. **授权请求器**：规范化请求、计算哈希并生成待签名文件。
2. **OpenSSH 签名适配器**：调用系统 OpenSSH 完成外部签名和公钥验签。
3. **防重放状态机**：原子登记授权 ID、请求哈希和执行状态。
4. **HeyGen Starfish 客户端**：只在所有前置检查通过后执行一次 POST，并负责可恢复下载。

本机 CosyVoice 与 VoxCPM2 Personal Voice 作为同一生产包的非付费任务接入编排器。它们不单独消耗 HeyGen 的费用额度，但脚本版本、配置标识和预期输出仍写入生产包，保证三版样音可比较、可追溯。

## 4. 密钥与信任模型

### 4.1 密钥位置

- 专用私钥：`%USERPROFILE%\.ssh\mpt_paid_generation_ed25519`
- 私钥必须使用口令保护，不复制到项目目录。
- 项目只保存对应公钥及批准人身份，例如 `hu-qiusheng`。
- OpenSSH 签名 namespace 固定为 `moneyprinter-paid-generation-v1`，避免签名被挪作其他用途。

### 4.2 首次配置

首次配置生成一对独立的 Ed25519 密钥，并把公钥登记到项目允许签名人清单。该操作只做一次；以后只有私钥轮换、丢失或主动撤销时才重新配置。

### 4.3 威胁边界

该设计重点防止：

- 未授权代码直接调用付费 API；
- 修改文案、音色、金额或版本后继续使用旧签名；
- 程序重启、异常恢复或重复运行导致第二次 POST；
- 日志泄露 API Key 或签名私钥。

防重放以本 Windows 用户的本地账本为权威，并把本机执行器 ID 写入签名请求。任务目录中的审计副本不是唯一权威账本。把私钥、执行器身份和账本整体恶意复制到另一台机器不属于本次本地事故防护范围。

## 5. 授权请求数据合同

待签名文件使用 UTF-8、无 BOM、LF 换行。规范化算法命名为 `mpt-json-c14n-v1`：对象键按 Unicode 码点排序，不输出无意义空白，金额用十进制定长字符串表示，禁止 NaN、Infinity 和二进制浮点金额。

核心字段如下：

```json
{
  "schema": "paid-generation-approval-request-v1",
  "canonicalization": "mpt-json-c14n-v1",
  "approval_id": "<uuid>",
  "client_request_id": "<uuid>",
  "executor_id": "<本机执行器标识>",
  "batch_id": "HB20260821",
  "content_id": "HC20260821-001",
  "version": "v01",
  "stage": "voice-samples",
  "approver": "胡秋生",
  "approved_business_date": "2026-08-21",
  "provider": "heygen",
  "billing": "paid",
  "endpoint": "/v3/voices/speech",
  "voice_name": "BOB - Voice 1",
  "voice_id": "dMkR1XwIkarpNqWUJLnX",
  "narration_sha256": "<sha256>",
  "request_body_sha256": "<sha256>",
  "production_bundle_sha256": "<sha256>",
  "max_authorized_cny": "1.00",
  "max_request_usd": "0.10",
  "pricing_rate_usd_per_second": "0.000667",
  "max_billable_seconds": 149,
  "expected_outputs": ["<相对路径及预期用途>"],
  "created_at": "<带时区的 ISO-8601 时间>"
}
```

`request_body_sha256` 绑定将实际发送给 HeyGen 的完整 JSON 请求体。`production_bundle_sha256` 还绑定三版样音的生产说明、脚本版本、各引擎配置标识和目标文件路径。请求创建后，任何字段变化都必须生成新的授权请求和新签名。

签名命令使用 OpenSSH `ssh-keygen -Y sign`，签名对象是规范化后的完整授权请求字节。验签必须同时核对签名人身份、namespace、公钥清单、执行器 ID 和规范化字节。

## 6. 费用闸门

本次签名同时记录人民币业务上限 `1.00` 和更保守的内部美元执行上限 `0.10`。

调用前必须完成：

1. 从当前官方声音列表重新确认 Voice ID 仍存在且兼容 Starfish。
2. 确认 API Key 仅从进程环境读取且非空，不输出其值。
3. 在官方支持的情况下读取账户可用额度；若额度接口不可用，则不得虚构余额结论，只记录“未能预检余额”。是否允许继续由签名策略决定，本次策略默认要求能确认 API 可用，但不把非权威缓存当余额保证。
4. 使用签名中固定的官方单价和保守时长估算器计算预计费用。
5. 预计时长不得超过 149 秒，预计费用不得超过 `$0.10`。
6. 文案哈希、请求体哈希、生产包哈希和签名全部一致。

保守时长估算至少取以下值中的最大值：脚本标注时长、按文本单位和慢速中文语速计算的时长、配置的最低安全时长。估算算法及版本必须写入授权请求，避免执行时悄然改变。

生成成功后，按 HeyGen 返回的实际音频时长计算审计费用估值并记录。若实际估值超过签名上限，任务标记为 `completed_over_estimate` 并禁止任何后续付费重试；这只能报警，不能撤销已经完成的服务端生成。

## 7. 防重放状态机

权威状态如下：

```text
draft
  -> awaiting_signature
  -> authorized
  -> submitting
  -> completed
  -> downloaded
  -> verified
```

失败和特殊状态：

- `rejected`：签名、哈希、身份、执行器、金额或配置不合法；不调用 HeyGen。
- `authorized_pending`：已授权，但仍缺少可安全重试的前置条件；保留原签名。
- `outcome_unknown`：进入 POST 提交区间后没有获得可确认响应；禁止自动重发。
- `download_pending`：已获得成功响应和音频 URL，但下载未完成；可使用同一授权反复恢复下载。
- `completed_over_estimate`：调用已完成，但事后估值超过本地估算上限；报警并结束，不重试。

### 7.1 原子预占

本地 SQLite 账本对 `approval_id`、`client_request_id` 和已签名请求哈希建立唯一约束。执行器在发起网络 POST 前，以单事务把授权从 `authorized` 改为 `submitting`。任何重复启动看到 `submitting` 都不得再次发送 POST。

每个状态变化同步写入任务目录的脱敏审计快照。快照写入采用临时文件、刷新和原子替换，避免半写文件被误认为有效状态。

### 7.2 网络错误规则

- 验签、声音列表查询、账户检查等只读预检失败：保留 `authorized_pending`，可自动重试，不重新签名。
- 在 POST 发送区间之前明确失败：可使用原授权恢复。
- 一旦进入 `submitting` 后发生超时、断连、解析失败或程序崩溃：进入 `outcome_unknown`，不自动重发，也不盲目要求新授权。
- 收到成功响应：立即持久化脱敏响应、HeyGen `request_id`、音频 URL、时长及响应哈希。
- 音频下载失败：进入 `download_pending`，只重试 GET 下载，不重发生成请求。

Starfish 接口没有已公开的服务端幂等键，这是选择上述保守规则的直接原因。

## 8. 用户交互

### 8.1 一次性密钥初始化

提供独立的“初始化付费授权密钥”入口。用户在可见的 Windows 终端中创建并确认私钥口令。程序随后只读取公钥并显示公钥指纹供登记。

### 8.2 每个新付费请求

1. MoneyPrinterTurbo 生成待签名请求并显示人类可读摘要：内容 ID、版本、文案摘要、Voice ID、费用上限、请求指纹。
2. 用户选择“批准并生成”，在 OpenSSH 提示中输入一次私钥口令。
3. 外部签名完成后，执行器自动验签并开始生产。
4. 同一不可变请求的预检恢复、下载恢复、归档和本机语音生成不再要求签名。

以下情况必须生成新请求并重新签名：文案、Voice ID、HeyGen 请求参数、版本、费用上限、目标生产包或执行器 ID 发生变化。

## 9. 产物与审计

每个生产版本至少保留：

- `approval-request.json`：规范化授权请求。
- `approval-request.json.sig`：OpenSSH 独立签名。
- `verification-receipt.json`：验签人、公钥指纹、namespace、验证时间和哈希。
- `execution-state.json`：脱敏状态快照。
- `heygen-response.sanitized.json`：不含 API Key 的响应记录。
- HeyGen BOB 最终音频。
- CosyVoice 与 VoxCPM2 Personal Voice 本机样音及各自配置回执。
- `hashes.sha256`：最终音频、脚本、请求和回执的哈希清单。
- `cost-audit.json`：签名上限、估算时长、返回时长、估算费用和价格来源。

API Key 只通过 `HEYGEN_API_KEY` 进程环境读取。错误处理在写日志前必须对请求头、环境变量值、URL 查询参数及异常对象做脱敏。

## 10. 组件边界

建议实现边界：

- `approval_contract`：规范化、哈希、模式校验和摘要渲染。
- `openssh_signing`：密钥初始化、公钥登记、签名启动和验签。
- `paid_generation_ledger`：SQLite 账本和状态迁移。
- `heygen_starfish`：声音预检、单次生成和下载。
- `voice_sample_orchestrator`：三引擎预检、统一执行、恢复和产物登记。

HeyGen 客户端不得自行决定是否付费。它只能接收账本已原子预占的执行凭证。编排器不得拥有私钥路径以外的私钥内容，也不得捕获口令。

## 11. 测试策略

自动化测试必须覆盖：

1. 相同数据产生完全一致的规范化字节与哈希。
2. 文案或任一请求参数修改一个字符后验签失败。
3. 错误签名人、错误 namespace、错误执行器或未登记公钥被拒绝。
4. `$0.10` 以上估算、149 秒以上估算或非法金额格式被拒绝，且 HeyGen 客户端未被调用。
5. 同一 `approval_id`、请求 ID 或请求哈希重复执行时，只允许一次账本预占。
6. `submitting` 状态下模拟断网、超时、响应解析失败和进程重启，均不产生第二次 POST。
7. 已保存成功响应后模拟下载失败，可多次恢复 GET 下载而不重新生成。
8. 日志、审计文件和测试失败输出不含 API Key、私钥或口令。
9. CosyVoice 或 VoxCPM2 Personal Voice 预检失败时，在付费 POST 之前停止，避免先付费后发现本机链路不可用。
10. 全部常规测试使用伪造 HTTP 传输和临时账本，不产生费用。

真实验收分两步：

- 只读验收：声音列表、Voice ID、公钥验签和 API 连接检查，不产生费用。
- 生产验收：只对已签名的 `HC20260821-001 / v01` 发起一次真实 HeyGen Starfish 请求，随后下载并登记三版样音。真实 POST 前必须再次验证测试全绿和账本未消费。

## 12. 验收标准

- 未签名、验签失败、内容变化、金额越界或授权已消费时，真实 HeyGen POST 次数为零。
- 对一份有效签名，正常路径中的真实 HeyGen POST 次数严格为一。
- 程序重启和下载恢复不再次提示授权。
- `outcome_unknown` 不自动重发。
- 三版样音均与同一版旁白脚本和生产包哈希关联。
- 所有生产产物具备可验证 SHA-256 和脱敏审计记录。
- API Key、私钥和口令不出现在仓库、日志与产物中。

## 13. 已批准的关键决策

1. 使用 Windows OpenSSH Ed25519 外部签名，私钥留在用户 `.ssh` 目录。
2. 同一不可变请求只授权一次；恢复与下载不重复授权。
3. Starfish POST 结果不确定时停止自动重发。
4. 本次人民币业务上限为 1 元，内部美元执行上限为 `$0.10`。
5. 先完成模拟测试和只读预检，再执行唯一一次真实付费请求。

