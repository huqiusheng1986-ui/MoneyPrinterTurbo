# Task 2 报告：成熟男声独立试听质量复核与匿名评分包

## 状态与提交

- 状态：`DONE_WITH_CONCERNS`。匿名评分包、只读自动复核和正式样片哈希复核均通过；没有也不应由机器或本报告宣布最终胜者。
- 实现提交：`556cc8e8ade2e9d1cf6fc07ac450e16605130a1d`。
- 范围：仅新增 `voice-auditions/qwen3-round2` 下的试听复核/评分文件、相关验证代码和测试；未修改 WAV、MP3、raw、`sample-003-2p5d`、`take05-full` 或发布接口。

## 可直接使用的匿名试听包

评分者只接触 `09_泛健康日更/work/benchmark-replica-v1/voice-auditions/qwen3-round2/blind-delivery/`：其中仅有三条匿名 MP3（`试听-01/02/03.mp3`）、播放表、评分表、AI 披露和非身份哈希收据。按播放表顺序填写评分表。

播放顺序固定为“试听-01 → 试听-02 → 试听-03”。交付目录内不存在 A/B/C 文件名、引擎、模型、音色、生成指令、种子、revision 或内部映射；所有公开文字物料包含显式披露：**本试听包使用人工智能合成配音。**

匿名方法的事实边界：交付目录与外层内部来源材料物理分目录。评分锁定前，评分者只取得 `blind-delivery/`，不取得外层的 manifest、README、raw 或 `blind-review-receipt-v1.json`。后者由非评分人员保存并在评分锁定后处理映射。

## 候选哈希绑定（不含来源身份）

| 匿名条目 | WAV SHA-256 | MP3 SHA-256 | 固定文本 SHA-256 |
| --- | --- | --- | --- |
| 试听-01 | `808b069448fa03b559c5dea478c1dc364980994acd7d68f73e26c55a884d6c11` | `a0d3a315b27664a4b430b3460315e6ebe24868d562e43edc3ca2f2f8122989ef` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |
| 试听-02 | `0f38bf26a4b510641dab967d8ae5d0e920cc5e2b220d056673221fc93b594bde` | `bc7a469ad2c59a54b6c8e66429d0579c529027e1f1a28104fcff1d40291cf168` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |
| 试听-03 | `dc354d5658923bde6f3cf71050b50484900f0024910d9b7b042fb654bcebe70b` | `16fd9b113d134eb81b170ea5ef4a4c83174db6a84155f7dd969cbfb9674f266f` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |

匿名文件到内部来源条目的对应关系仅在外层 `blind-review-receipt-v1.json` 保存；交付目录只含非身份 `hashes-v1.json`。自动检查会重新计算内部 WAV/MP3/raw 与交付 MP3 的哈希；不会只信任 JSON 内的声明。

## 机器可验证结论

以下结论是自动复核的事实，不代表听感结论：

| 项目 | 独立复测结果 | 结论 |
| --- | --- | --- |
| 文本输入一致性 | manifest 固定文本及三条候选文本哈希均为 `3f961a…f67ee` | PASS：三条候选记录的输入文本相同 |
| WAV 媒体格式 | 3/3 为 48 kHz、单声道、`pcm_s24le` | PASS |
| 交付 MP3 媒体格式 | 3/3 为 48 kHz、单声道 MP3；探测码率分别为 192486、192517、192610 bps | PASS：均高于 160 kbps 门槛 |
| 时长 | 试听-01=19.680 s；试听-02=18.480 s；试听-03=20.720 s | PASS：与 manifest 逐条相符；时长差是候选表达差异，非统一速度处理 |
| WAV 响度 / 真峰值 | 试听-01=-19.00 LUFS / -2.12 dBTP；试听-02=-19.18 / -2.00；试听-03=-19.04 / -2.00 | PASS：WAV 仍满足原标准化复测 |
| 交付 MP3 响度 / 真峰值 | 试听-01=-19.27 / -2.39；试听-02=-19.44 / -2.25；试听-03=-19.30 / -2.26 | PASS：评分者实际 MP3 的 LUFS 最大差值 0.17 LU、真峰值最大差值 0.14 dB，均低于 0.25 门槛 |
| 交付目录 / 评分表 | 精确白名单的七个匿名文件；三条匿名标签与六维完整，公开文字无来源身份且含 AI 披露 | PASS |
| 隔离与来源记录 | manifest policy 记录：未用参考音频、对标账号声纹/克隆、网络音频上传、付费云调用；模型来源记录为官方来源、Apache-2.0 | PASS（记录一致性）。这不是对外部供应链或许可证文本的独立法律审计。 |

只读验证命令：

```powershell
.\.venv\Scripts\python.exe 09_泛健康日更\scripts\verify_qwen3_round2_blind_review.py
```

它会输出三条匿名项的实际时长、LUFS 与真峰值，并在哈希、正式样片绑定、匿名边界、媒体格式或评分表结构任一不符时失败。

## 正式样片前后哈希复核

`manifest-v1.json` 的生成前/后记录彼此一致；本任务验证时重新计算的当前绑定也完全一致：

| 绑定 | SHA-256 |
| --- | --- |
| review-pack manifest | `3461aaee8fb97a4a83c928cfd5dd48a04c2dcbc9c4eeb3c193177c7db2163594` |
| review-pack | `3cc5d867409e648f6ce76961a38af768829f002de542d523c34555f64f60dc0f` |
| 正式 draft.mp4 | `6369a75ba17944ebdbdcd62ee8b7ecb0c0a1bb29af92175a8edeced1355d2cf1` |
| voice provenance | `9660e0b3edb8157ee18d982aa183ef092bcb33cf1520e2ca25a9988e2f231f73` |
| `take05-full` 来源绑定 | `81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1` |
| authorized voice manifest | `74c4070aa779226ccf09a678fc44d12a3e936e07f80fdc8aa3a9484010023614` |

因此，生成前、生成后和 Task 2 当前复核三次均没有证据显示正式样片或 `take05-full` 发生变化。

## 评分边界与人工待办

评分表包含且仅要求以下六维：自然度、成熟权威感、亲和力、节奏、重点表达、合成瑕疵（5 分表示未听到瑕疵）。以下事项均标为**需人工盲听**：

1. 实际朗读是否全文读全，有无漏读、增读、吞字或句意错误。
2. 中文发音是否准确、清楚、自然，尤其是“是不是”“打架”“踏实”“本来”等词。
3. 六维听感评分及任何音色跳变、异常气口、齿音、爆破音和不自然韵律。
4. 多名试听者的分歧；应保留逐人原始评分，而不是让均值遮蔽分歧。

没有运行或引用 ASR 结论：ASR 即使存在，也只能辅助发现疑点，不能证明中文读音、韵律、自然度或受众偏好。响度、时长、哈希也同样不能推出这些结论。

## 测试与完整结果

1. `\.venv\Scripts\python.exe -m pytest -q test\services\test_authorized_voice.py test\services\test_benchmark_neural_voice_audition.py test\services\test_benchmark_2p5d_sample.py test\services\test_benchmark_replica_pipeline.py test\services\test_qwen3_round2_audition.py test\services\test_qwen3_round2_review.py`
   - `110 passed in 201.17s (0:03:21)`。
2. `\.venv\Scripts\ruff.exe check app\services\qwen3_round2_audition.py app\services\qwen3_round2_review.py 09_泛健康日更\scripts\verify_qwen3_round2_blind_review.py test\services\test_qwen3_round2_audition.py test\services\test_qwen3_round2_review.py`
   - `All checks passed!`。
3. `\.venv\Scripts\python.exe -m py_compile app\services\qwen3_round2_review.py 09_泛健康日更\scripts\verify_qwen3_round2_blind_review.py`
   - 退出码 0。
4. `git diff --check`
   - 退出码 0。

## 风险 / 结论

本包现在可用于人工盲听，但尚不可用于“最佳声音”结论或替换正式样片。最大剩余风险不是技术格式，而是操作纪律：若评分者提前看到 manifest，或只由一人、单一设备、单次试听评分，结果会有明显身份偏差和偶然性。

## Fix round 1/5：审查 Important 修复

- 修复提交：见本轮提交记录。
- 没有重新生成任何音频，也没有改动原始 `candidate-a/b/c.mp3`、WAV、raw、正式样片或 `take05-full`。`blind-delivery/` 中的三个匿名 MP3 是逐字节复制件，自动检查会同时重算内部来源 MP3 与匿名交付 MP3 的 SHA-256。

### Important 1：物理匿名交付边界

评分者现在只获得 `voice-auditions/qwen3-round2/blind-delivery/`。该目录的允许文件恰好为：`试听-01.mp3`、`试听-02.mp3`、`试听-03.mp3`、播放表、评分表、AI 披露与非身份哈希收据；没有 A/B/C 文件名、内部映射、manifest、raw 或模型信息。外层 `blind-review-receipt-v1.json` 仅供非评分人员保存匿名文件到内部来源条目的映射。

验证器对交付目录实施精确文件白名单，拒绝额外文件、子目录、符号链接和任何文本物料中的来源身份词；并验证播放表只引用匿名文件名。新增测试会把一个 `manifest-v1.json` 放进交付目录，确认验证器因白名单失败。

### Important 2：评分者实际 MP3 的声学复测

验证器保留原始 WAV 复测，同时直接对 `blind-delivery/` 中评分者实际播放的 MP3 运行 FFmpeg `loudnorm`。验收采用相互差值（而不是把 MP3 编码后数值冒充 WAV 目标）：LUFS 最大差值不得超过 `0.25 LU`，真峰值最大差值不得超过 `0.25 dB`。

| 匿名交付项 | WAV LUFS / dBTP | 交付 MP3 LUFS / dBTP |
| --- | --- | --- |
| 试听-01 | -19.00 / -2.12 | -19.27 / -2.39 |
| 试听-02 | -19.18 / -2.00 | -19.44 / -2.25 |
| 试听-03 | -19.04 / -2.00 | -19.30 / -2.26 |

交付 MP3 的 LUFS 最大差值为 `0.17 LU`，真峰值最大差值为 `0.14 dB`，均通过门槛。新增回归测试会以真实 FFmpeg 重编码把匿名 MP3 提高 6 dB，并同步伪造内部哈希记录；验证器仍在 MP3 相互差值检查处拒绝它，证明检查没有只依赖哈希或 WAV。

### Important 3：policy 与来源绑定

试听 validator 现在要求 policy 恰好包含并均为 `false` 的五项：`formal_sample_replaced`、`network_audio_upload`、`paid_cloud_calls`、`reference_audio_used`、`target_account_voice_copied_or_cloned`。缺失、额外或非 false 的字段均失败。

它还要求官方 repository 与 models URL、许可证、两条固定 revision，并要求每位候选记录 `model_revision`；候选的模型标识、生成方式、引擎和许可证必须与相应官方模型/revision 绑定。生成脚本也会写入 `model_revision`，以免后续重新生成时丢失绑定。新增测试覆盖遗漏 policy 字段和篡改候选 revision。

### Fix round 1 验证结果

1. `\.venv\Scripts\python.exe -m pytest -q test\services\test_qwen3_round2_review.py test\services\test_qwen3_round2_audition.py`
   - `20 passed in 8.49s`。
2. `\.venv\Scripts\python.exe 09_泛健康日更\scripts\verify_qwen3_round2_blind_review.py`
   - 退出码 0；输出三条交付 MP3 的实测 LUFS/真峰值、WAV 对照值和两项相互差值门槛。
3. Ruff：`All checks passed!`；`py_compile` 退出码 0；`git diff --check` 退出码 0。

## Final audit fix：实际样片与完整运行时收据

- 本轮只更新验证代码、测试、`manifest-v1.json` 的收据及报告；未重新生成或改写任何候选 WAV/MP3/raw，未替换正式样片，也未改写 `take05-full.wav`。
- 当前 `manifest-v1.json` SHA-256：`35e479c5060f374a3562712cad495026465c6e399b1c4ae33ea53922489f204d`。Task 1 报告中原 `2b563e…927b0` 已明确保留为初次生成时、修复前的 SHA-256。

### 实际授权样片重哈希

验证器将授权 manifest 的 `direct_narration.relative_path` 限制为相对于一个固定、只读、非链接的授权声音根目录的普通文件；每次 `--verify-only` 都重新计算该实际 `take05-full.wav` 的 SHA-256，而不只信 provenance 或授权 manifest 中的声明。实测值仍为 `81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1`，并与正式样片前后绑定一致。

回归测试分别覆盖实际源 WAV 正常匹配、字节篡改和缺失；篡改或缺失均被拒绝。该检查只证明这个固定来源文件与记录一致，不能证明其内容在听感上或法律授权上适合任何新用途。

### 本地模型完整运行时收据

`manifest-v1.json` 现在为两个实际加载的 `D:\AI\models\qwen3-tts` 本地模型保存独立收据：精确官方 model id、固定 revision、13 个必需运行时文件的相对路径/SHA-256/下载 metadata revision 与 ETag，以及模型卡 `README.md` YAML 的 `apache-2.0` license。`--verify-only` 对实际本地目录重新计算后要求与收据逐项完全一致；两个模型仍分别固定到 `0c0e3051f131929182e2c023b9537f8b1c68adfe` 与 `5ecdb67327fd37bb2e042aab12ff7391903235d3`。

回归测试覆盖必需文件删除、运行时文件字节修改、同步伪改 revision/receipt，以及模型卡 license 不匹配。模型目录本体与大模型权重均未纳入 Git。本检查验证本地文件、下载 metadata 和声明的一致性，不是上游仓库、下载链路或许可证合规的独立审计。

### Final audit 验证结果

1. `\.venv\Scripts\python.exe -m pytest test/services/test_qwen3_round2_audition.py test/services/test_qwen3_round2_review.py -q`
   - `26 passed in 52.25s`。
2. `\.venv\Scripts\python.exe 09_泛健康日更\scripts\render_qwen3_round2_auditions.py --verify-only`
   - 退出码 0；3 条候选、两份完整本地模型收据，以及正式 draft/voice provenance/实际 `take05-full` 的前后绑定均一致。
3. `\.venv\Scripts\python.exe 09_泛健康日更\scripts\verify_qwen3_round2_blind_review.py`
   - 退出码 0；匿名交付白名单、哈希绑定、MP3 与 WAV 媒体/响度复测均通过。
4. Ruff（审核相关 6 个代码/测试文件）：`All checks passed!`；`py_compile`（两个 validator 与两个脚本）退出码 0；`git diff --check` 退出码 0。
5. `\.venv\Scripts\python.exe -m pytest -q test/services/test_authorized_voice.py test/services/test_benchmark_2p5d_sample.py test/services/test_qwen3_round2_audition.py test/services/test_qwen3_round2_review.py`
   - `58 passed in 57.37s`；覆盖授权声音、正式样片与试听/评分包的交叉回归。

## Final audit fix round 2：强制 ETag 内容校验与不可重设基线

- 本轮只补充运行时收据字段、验证代码、测试和报告；没有改动或重生成候选音频、raw、正式样片或 `take05-full.wav`。
- 受控迁移仅更新现有 `manifest-v1.json` 的两个模型运行时收据，不改写 `protected_sample_bindings`。当前 manifest SHA-256：`215587a705dd27d9d5464ec12e72071f7f52dfc5d2c96172368e34a81e58f216`。

每个 13 项运行时文件现在都要求下载 metadata 的 ETag 存在且可验证：64 位十六进制按文件 SHA-256，40 位十六进制按 Git blob SHA-1（含 `blob <size>\0` 头）；缺失或其他格式失败。收据逐项记录原始 ETag、算法和实算值，验证时重新计算并要求完全一致。两个模型合计 26 项在本机严格复核通过。

此前用于更新既有 manifest 的 `--refresh-provenance` 与其重写 before/after 绑定的逻辑已删除；渲染器不再提供重设历史基线的入口。回归测试确认该参数被 argparse 拒绝，并覆盖 ETag 缺失、SHA-256 不匹配和 Git blob SHA-1 不匹配。

本检查仍只证明本地缓存文件、metadata 与记录的一致性；它不能取代上游下载渠道、仓库真实性、许可证合规或人工听感审查。

验证命令与结果：

1. `\.venv\Scripts\python.exe -m pytest -q test/services/test_qwen3_round2_audition.py`：`24 passed in 1.91s`。
2. `\.venv\Scripts\python.exe 09_泛健康日更\scripts\render_qwen3_round2_auditions.py --verify-only`：退出码 0；3 条候选、26 个严格 ETag 运行时文件与全部正式资产绑定一致。
3. Ruff：`All checks passed!`；`py_compile` 退出码 0；六项正式资产 SHA-256 均与既有基线一致。
