# Task 2 报告：成熟男声独立试听质量复核与匿名评分包

## 状态与提交

- 状态：`DONE_WITH_CONCERNS`。匿名评分包、只读自动复核和正式样片哈希复核均通过；没有也不应由机器或本报告宣布最终胜者。
- 实现提交：`556cc8e8ade2e9d1cf6fc07ac450e16605130a1d`。
- 范围：仅新增 `voice-auditions/qwen3-round2` 下的试听复核/评分文件、相关验证代码和测试；未修改 WAV、MP3、raw、`sample-003-2p5d`、`take05-full` 或发布接口。

## 可直接使用的匿名试听包

评分者只接触以下五个文件，按播放表的顺序填写评分表：

1. `09_泛健康日更/work/benchmark-replica-v1/voice-auditions/qwen3-round2/blind-playback-order-v1.m3u`
2. `09_泛健康日更/work/benchmark-replica-v1/voice-auditions/qwen3-round2/blind-scorecard-v1.md`
3. `candidate-a.mp3`、`candidate-b.mp3`、`candidate-c.mp3`

播放顺序固定为“试听 01 → 试听 02 → 试听 03”。公开播放表和评分表都不出现引擎、模型、音色、生成指令、种子或 revision；它们也包含显式披露：**本试听包使用人工智能合成配音。**

匿名方法的事实边界：这不是密码学隔离。评分前必须不给评分者 `manifest-v1.json`、`README.md`、`raw/` 或 `blind-review-receipt-v1.json` 的访问权限；否则评分者可以从 manifest 反查来源，盲听即被破坏。评分锁定后由非评分人员依据内部收据揭示映射。

## 候选哈希绑定（不含来源身份）

| 匿名条目 | WAV SHA-256 | MP3 SHA-256 | 固定文本 SHA-256 |
| --- | --- | --- | --- |
| 试听 01 | `808b069448fa03b559c5dea478c1dc364980994acd7d68f73e26c55a884d6c11` | `a0d3a315b27664a4b430b3460315e6ebe24868d562e43edc3ca2f2f8122989ef` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |
| 试听 02 | `0f38bf26a4b510641dab967d8ae5d0e920cc5e2b220d056673221fc93b594bde` | `bc7a469ad2c59a54b6c8e66429d0579c529027e1f1a28104fcff1d40291cf168` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |
| 试听 03 | `dc354d5658923bde6f3cf71050b50484900f0024910d9b7b042fb654bcebe70b` | `16fd9b113d134eb81b170ea5ef4a4c83174db6a84155f7dd969cbfb9674f266f` | `3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee` |

对应关系与公开文件白名单写在 `blind-review-receipt-v1.json`。自动检查会重新计算全部 WAV、MP3、raw 哈希；不会只信任 JSON 内的声明。

## 机器可验证结论

以下结论是自动复核的事实，不代表听感结论：

| 项目 | 独立复测结果 | 结论 |
| --- | --- | --- |
| 文本输入一致性 | manifest 固定文本及三条候选文本哈希均为 `3f961a…f67ee` | PASS：三条候选记录的输入文本相同 |
| WAV 媒体格式 | 3/3 为 48 kHz、单声道、`pcm_s24le` | PASS |
| MP3 媒体格式 | 3/3 为 48 kHz、单声道 MP3；探测码率分别为 192486、192517、192610 bps | PASS：均高于 160 kbps 门槛 |
| 时长 | 试听 01=19.680 s；试听 02=18.480 s；试听 03=20.720 s | PASS：与 manifest 逐条相符；时长差是候选表达差异，非统一速度处理 |
| 响度 / 真峰值 | 试听 01=-19.00 LUFS / -2.12 dBTP；试听 02=-19.18 / -2.00；试听 03=-19.04 / -2.00 | PASS：均在 -19 LUFS 目标的 ±0.25 LU 内，且真峰值不高于 -1.90 dBTP |
| 播放表 / 评分表 | 三条匿名标签完整，六维均存在，公开文件未含引擎、模型或音色身份字段，且含 AI 披露 | PASS |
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
