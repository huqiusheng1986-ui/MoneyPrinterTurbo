# Task 1 报告：本地生成与标准化

## 状态与提交

- 状态：`DONE_WITH_CONCERNS`
- 实现提交：`a3e71ef9a3ab625aede20a6343b0d5360201987f`
- 试听目录：`09_泛健康日更/work/benchmark-replica-v1/voice-auditions/qwen3-round2`
- 结论边界：三条候选、可追溯清单、标准化和自动检查已完成；声音自然度、中文发音和是否优于既有方案仍需 Task 2 人工盲听，不能由媒体指标推出。

## 候选

统一试听文本逐字为：

`你是不是也有过这种时候？中午饭刚吃完，眼皮就开始打架。很多人第一反应就是：是不是这顿饭吃错了？先别急，真不一定。昨晚没睡踏实，上午又一直坐着，人到了中午，本来就容易没精神。`

文本 SHA-256：`3f961a0c6200902c468eaabacabd44b4b861967cdcdb11598fde353a97af67ee`

| 候选 | 官方路径 | 说明 | 种子 | 模型加载 / 生成 | 时长 |
| --- | --- | --- | ---: | ---: | ---: |
| candidate-a | CustomVoice / `Uncle_Fu` | 随和可信、平稳自然、轻微呼吸 | 1201 | 8.953 s / 54.009 s | 20.720 s |
| candidate-b | CustomVoice / `Uncle_Fu` | 节奏更强、重点与转折更清楚 | 1202 | 0.000 s（复用模型）/ 49.712 s | 19.680 s |
| candidate-c | VoiceDesign / 原创设计 | 低而温和、稳定可信、自然口语转折 | 1203 | 3.516 s / 46.981 s | 18.480 s |

共同采样参数：`do_sample=true`、`top_p=0.9`、`temperature=0.7`、`max_new_tokens=2048`、语言 `Chinese`。完整指令保存在 `manifest-v1.json`。

VoiceDesign 真实调用 `generate_voice_design` 成功，未发生 OOM 或 Windows 运行失败，故没有生成降级证据文件，也没有把 `Uncle_Fu` 降级结果伪称为 VoiceDesign。总生成与标准化耗时为 `168.040 s`。

## 模型、授权与环境

- 官方代码/包：Qwen3-TTS，`qwen-tts 0.1.1`，来源 `https://github.com/QwenLM/Qwen3-TTS`。
- CustomVoice：`Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`，revision `0c0e3051f131929182e2c023b9537f8b1c68adfe`。
- VoiceDesign：`Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`，revision `5ecdb67327fd37bb2e042aab12ff7391903235d3`。
- 两份官方本地模型卡均声明 `license: apache-2.0`；试听包 manifest 记录为 `Apache-2.0`。
- 未使用对标账号音频、声纹、参考音频、声音克隆 API、付费云或网络音频上传。
- Python `3.11.15`；PyTorch `2.7.1+cu128`；torchaudio `2.7.1+cu128`；FFmpeg/ffprobe `9.0.1`；GPU 为 NVIDIA GeForce RTX 4070 Laptop GPU，显存 `8188 MiB`。
- venv：`D:\AI\venvs\qwen3-tts`，当前 `7,284,480,273 bytes`（`6.784 GiB`）。前次中断遗留环境为 `6.762 GiB`，本轮复用，没有无条件重建。
- 模型与缓存：`D:\AI\models\qwen3-tts`；`HF_HOME`、`HUGGINGFACE_HUB_CACHE`、`TORCH_HOME`、`TEMP`、`TMP` 均定向到 `D:\AI`。
- 默认 C 盘 Hugging Face 缓存最后修改时间仍为 `2026-06-16`，本轮没有写入；生成前 C 盘仅约 `2.73 GB` 可用，因此这一隔离是必要约束。

### 下载与环境修复

- 两个模型净文件：CustomVoice `4,520,220,349 bytes`，VoiceDesign `4,520,165,231 bytes`，合计 `9,040,385,580 bytes`（约 `8.420 GiB`）。
- 两模型下载总耗时：`596.906 s`；下载完成后 D 盘约 `35.24 GB` 可用。
- 初始环境可复现错误：`torch 2.7.1+cu128` 搭配 `torchaudio 2.11.0`，导入 torchaudio 稳定报 `OSError: [WinError 127] 找不到指定的程序`。
- 最小修复：从 PyTorch 官方 CUDA 12.8 wheel 源将 torchaudio 对齐到 `2.7.1+cu128`；下载约 `4.7 MB`，耗时 `3.317 s`。修复后 CUDA、torchaudio 与 Qwen 导入成功，导入耗时 `20.626 s`。
- 前次中断前的完整 venv 初装下载耗时没有留在 ledger，无法可靠补报；这里没有虚构该数字。

## 标准化与哈希

- 原始 Qwen WAV 保存在 `raw/`，未覆盖。
- 标准 WAV：FFmpeg 两遍 loudnorm，目标 `-19 LUFS / -2 dBTP`，`48 kHz`、单声道、`pcm_s24le`。
- 便携版 MP3：从标准 WAV 编码，`48 kHz`、单声道、`libmp3lame 192 kbps`；自动检查要求探测码率至少 `160 kbps`。
- 未做速度拉伸或音高变换。

| 候选 | WAV SHA-256 | MP3 SHA-256 | raw SHA-256 | 复测 LUFS / dBTP | MP3 探测码率 |
| --- | --- | --- | --- | ---: | ---: |
| candidate-a | `dc354d5658923bde6f3cf71050b50484900f0024910d9b7b042fb654bcebe70b` | `16fd9b113d134eb81b170ea5ef4a4c83174db6a84155f7dd969cbfb9674f266f` | `989f32e53731db0ecb8351f49426a987d843e2802032cc68f5523dd63ae6b29a` | `-19.04 / -2.00` | `192610 bps` |
| candidate-b | `808b069448fa03b559c5dea478c1dc364980994acd7d68f73e26c55a884d6c11` | `a0d3a315b27664a4b430b3460315e6ebe24868d562e43edc3ca2f2f8122989ef` | `e217105a35dbb8f87c0e964bb3c02794fde67db14919d74c92e38a6c2b90ff19` | `-19.00 / -2.12` | `192486 bps` |
| candidate-c | `0f38bf26a4b510641dab967d8ae5d0e920cc5e2b220d056673221fc93b594bde` | `bc7a469ad2c59a54b6c8e66429d0579c529027e1f1a28104fcff1d40291cf168` | `e1fb0d1dc66c2de7afeac08db72249755a1daae1bc5ae3de33df3d0a1ce4a685` | `-19.18 / -2.00` | `192517 bps` |

三条标准 WAV 的独立 ffprobe 复测均为 `48000 Hz / 1 channel / pcm_s24le`。初始生成时的 manifest SHA-256 为 `2b563e8838601b7fd6eed0c20617a6d410fd20f2b5128ec8154b92806b6927b0`；后续审查修复先补充运行时模型文件收据（`35e479c5…204d`），再补充严格 ETag 算法/实算值收据后，当前 `manifest-v1.json` SHA-256 为 `215587a705dd27d9d5464ec12e72071f7f52dfc5d2c96172368e34a81e58f216`。README SHA-256 为 `435b44189160a29efe8285ffa6b350847d61482be94d6ae0990bc803f5027b73`。

## 正式样片前后绑定

以下值在生成前、生成后、最终 `--verify-only` 复核时完全相同：

| 绑定 | 前 | 后 |
| --- | --- | --- |
| review-pack manifest | `3461aaee8fb97a4a83c928cfd5dd48a04c2dcbc9c4eeb3c193177c7db2163594` | 同前 |
| review-pack | `3cc5d867409e648f6ce76961a38af768829f002de542d523c34555f64f60dc0f` | 同前 |
| 正式 draft.mp4 | `6369a75ba17944ebdbdcd62ee8b7ecb0c0a1bb29af92175a8edeced1355d2cf1` | 同前 |
| voice provenance | `9660e0b3edb8157ee18d982aa183ef092bcb33cf1520e2ca25a9988e2f231f73` | 同前 |
| `take05-full` 来源绑定 | `81aea16e29b90fef6639187fba5b5ee34b1c83782bd49ba4d481d832be592ed1` | 同前 |
| authorized voice manifest | `74c4070aa779226ccf09a678fc44d12a3e936e07f80fdc8aa3a9484010023614` | 同前 |

没有修改 `sample-003-2p5d`、`take05-full` 或正式审核包；所有新媒体均位于 `voice-auditions/qwen3-round2`。

## 测试命令与完整结果

1. `\.venv\Scripts\python.exe -m pytest -q test/services/test_qwen3_round2_audition.py`
   - 结果：`7 passed in 2.12s`
2. `\.venv\Scripts\python.exe -m pytest -q test/services/test_authorized_voice.py test/services/test_benchmark_neural_voice_audition.py test/services/test_benchmark_2p5d_sample.py test/services/test_benchmark_replica_pipeline.py test/services/test_qwen3_round2_audition.py`
   - 最终结果：`101 passed in 175.70s (0:02:55)`
3. `D:\AI\venvs\qwen3-tts\Scripts\python.exe 09_泛健康日更\scripts\render_qwen3_round2_auditions.py --verify-only`
   - 结果：`candidate_count=3`，ID 为 `candidate-a/b/c`；WAV、MP3、raw 哈希，固定文本哈希，模型 revision，VoiceDesign 状态和当前正式样片绑定全部通过。
4. `\.venv\Scripts\ruff.exe check app/services/qwen3_round2_audition.py 09_泛健康日更/scripts/render_qwen3_round2_auditions.py test/services/test_qwen3_round2_audition.py`
   - 结果：`All checks passed!`
5. `\.venv\Scripts\python.exe -m py_compile app\services\qwen3_round2_audition.py 09_泛健康日更\scripts\render_qwen3_round2_auditions.py`
   - 结果：退出码 `0`，无输出。
6. 独立 FFprobe + FFmpeg loudnorm 复测
   - 结果：3/3 WAV 为 48 kHz 单声道 PCM 24-bit；实测响度与真峰值见上表；3/3 MP3 高于 160 kbps 门槛。
7. `git diff --cached --check`
   - 结果：退出码 `0`，无空白错误。

## 自审与已知问题

- 自审确认：没有参考音频/克隆入口；输出路径隔离；脚本拒绝覆盖既有试听目录；正式样片绑定会在生成前后和 `--verify-only` 时重新计算；三个候选必须共享固定文本哈希；VoiceDesign 只有真实成功或带可哈希失败证据的降级两种合法状态。
- 自动检查能证明输入文本、文件完整性、媒体格式、响度可比性和来源记录，不能证明模型没有错读、多音字错误、韵律瑕疵，也不能证明候选主观上优于 HeyGen、系统声或 IndexTTS；这些必须人工盲听。
- `flash-attn` 未安装，Qwen 使用官方支持的 PyTorch SDPA 路径，影响速度而非本次产物正确性。
- SoX 未安装；Qwen 包导入会打印可选工具警告。本流程音频保存使用 soundfile、标准化使用 FFmpeg，实际生成与检查均通过。
- venv 中仍有前次失败安装留下的 `~orch*` 目录，因此 pip 会打印 `Ignoring invalid distribution ~orch` 警告；当前 torch/torchaudio/CUDA 运行已验证，但环境后续可单独清理，不应在本任务里冒险删除大目录。

## Fix round 1/5：Important 审查修复

- 修复实现提交：`85d98eedea299bebedabef42d7c92391c3dd2e37`
- 本轮保留既有三条试听音频、raw、MP3 与 manifest，未重新生成，也未修改正式样片。

### 修复内容

1. 隔离输出强制约束
   - `build_auditions()` 现在首先解析并比较目标路径，只允许唯一目录 `09_泛健康日更/work/benchmark-replica-v1/voice-auditions/qwen3-round2`。
   - 非法 `--output` 会在设置缓存环境、读取正式样片或创建任何目录之前失败；包括正式 `sample-003-2p5d` 下的新子目录。
2. 模型与缓存根目录强制约束
   - 生成只接受 `D:\AI\models\qwen3-tts`；C 盘和其他 D 盘目录都会在 `_configure_cache()` 前失败，不能用 `--models-root` 绕过大模型/缓存隔离。
3. revision 绑定实际加载模型
   - 不再从独立 `huggingface-cache/.../refs/main` 读取 revision。
   - revision 改从 `from_pretrained()` 实际加载目录内 `.cache/huggingface/download/*.metadata` 读取。
   - 同时重新计算并核对主 `model.safetensors` 与 `speech_tokenizer/model.safetensors` 的 SHA-256；两个权重必须匹配各自下载元数据且来自同一 revision，否则生成失败。
   - 对现有两个真实本地模型做了只读全权重校验：CustomVoice 得到 `0c0e3051f131929182e2c023b9537f8b1c68adfe`，VoiceDesign 得到 `5ecdb67327fd37bb2e042aab12ff7391903235d3`，均与既有 manifest 一致；校验耗时 `7.377 s`。

### 新增边界测试与完整结果

新增 5 个用例覆盖：正式样片目录逃逸、C 盘模型根、非规范 D 盘模型根、cache ref 与本地目录 revision 分叉、权重被修改但元数据未变。

1. RED：`\.venv\Scripts\python.exe -m pytest -q test/services/test_qwen3_round2_audition.py -k "generation_rejects or model_revision_comes or model_revision_rejects"`
   - 修复前结果：`5 failed, 7 deselected in 0.16s`；失败分别证明路径门禁尚未执行、revision 错取 cache ref、篡改权重未被拒绝。
2. GREEN：同一命令
   - 修复后结果：`5 passed, 7 deselected in 0.10s`。
3. 聚焦全文件：`\.venv\Scripts\python.exe -m pytest -q test/services/test_qwen3_round2_audition.py`
   - 结果：`12 passed in 3.33s`。
4. 既有试听包：`D:\AI\venvs\qwen3-tts\Scripts\python.exe 09_泛健康日更\scripts\render_qwen3_round2_auditions.py --verify-only`
   - 结果：`candidate_count=3`，ID `candidate-a/b/c`；正式样片 before/after 六项绑定全部通过且相同。
5. 静态检查：`\.venv\Scripts\ruff.exe check 09_泛健康日更/scripts/render_qwen3_round2_auditions.py test/services/test_qwen3_round2_audition.py`
   - 结果：`All checks passed!`
6. 编译检查：`\.venv\Scripts\python.exe -m py_compile 09_泛健康日更\scripts\render_qwen3_round2_auditions.py`
   - 结果：退出码 `0`，无输出。
7. `git diff --check`
   - 结果：退出码 `0`；只有 Git 的 LF→CRLF 工作区提示，无空白错误。

### Deferred minor

- 审查记录的 minor（validator 尚未独立复核 manifest duration/LUFS/true-peak）按本轮指令 deferred，未夹带到 fix round 1。
