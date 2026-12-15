# Lab4 语音大模型交互系统（TRAE IDE 开发）

Flask + WebSocket + llama.cpp（llama-server）+ 离线语音识别 + 本地 TTS 的语音对话系统，
并包含延伸实验：多角色语音人格与情感化 TTS（`persona/` 子项目）。

## 链路

```
麦克风 → MediaRecorder → base64 → WebSocket → 转码 16 kHz 单声道
      → Vosk 离线识别 → llama-server（OpenAI 兼容） → TTS（SAPI / edge-tts）
      → base64 → 浏览器播放
```

## 目录

```
app.py                 后端入口：Flask + Socket.IO + LLM/TTS/ASR 封装 + VAD + 分阶段计时
templates/index.html   页面结构
static/js/app.js       录音、上传、播放、识别结果回填
static/css/style.css   样式与响应式（≤640 px 头部改纵向）
tests/bench.py         链路时延基准（Socket.IO 客户端直发事件）
tests/smoke_test.py    冒烟测试（固定 wav 走完整链路）
persona/               延伸实验：四角色人格 + 情绪韵律 + 按角色隔离上下文
results/               实验证据：bench/persona JSON、音频样本、截图、插图、日志
models/                第三方模型与二进制（不入库，需自行下载）
```

## 环境

- Windows 11，Python 3.12
- llama.cpp `llama-server`（b13304），模型 `Qwen3.5-2B-Q4_K_M.gguf`
- ffmpeg（转码）；Vosk 中文小模型 `vosk-model-small-cn-0.22`

`models/` 需要放置：

```
models/llama-server.exe            以及同目录的 ggml-*.dll
models/Qwen3.5-2B-Q4_K_M.gguf
models/vosk-model-small-cn-0.22/   解压 vosk-model-small-cn
```

## 启动

```powershell
# 1) 推理服务
.\models\llama-server.exe -m models\Qwen3.5-2B-Q4_K_M.gguf -c 4096 --jinja --reasoning off --port 8080

# 2) 主项目（5000）
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
.\venv\Scripts\python -u app.py

# 3) 延伸实验（5002，另开一个终端）
.\venv\Scripts\python -u persona\app.py
```

联通性检查：<http://127.0.0.1:5000/health>
返回 `{"flask":"ok","llama_server":"ok","tts_engine":"sapi","asr":"vosk"}`。

## 配置（.env）

| 配置项 | 取值 | 说明 |
|---|---|---|
| `LLAMA_API_BASE` | `http://127.0.0.1:8080/v1` | 必须用 127.0.0.1，localhost 会因 IPv6 超时回退每请求多等约 2 s |
| `HISTORY_MAX` | `6` | 只保留最近 6 条消息，控制 prompt 长度 |
| `LLM_MAX_TOKENS` | `120` | 限制单轮生成长度，抑制长尾延迟 |
| `HISTORY_IDLE_RESET` | `300` | 空闲 5 分钟清空上下文 |
| `VAD_THRESHOLD_DBFS` | `-42` | 低于该音量视为静音，直接提示重录 |
| `TTS_ENGINE` | `sapi` | `sapi` 本地约 130 ms/句；`edge` 音质更好但约 2.2~2.7 s/句 |
| `VOSK_MODEL_DIR` | `models/vosk-model-small-cn-0.22` | 存在即启用离线识别 |

## 实测结果（详见 results/）

| 指标 | 优化前 | 优化后 |
|---|---|---|
| 文本链路服务端总计 | 6236.8 ms | 4505.1 ms |
| LLM 均值 / 最大 | 6021.0 / 14749.6 ms | 4347.3 / 7567.3 ms |
| 语音链路总计 | 6780.0 ms | 6524.6 ms（ASR 1452.3 + LLM 4929.0 + TTS 132.0 + 转码 10.0） |

延伸实验：四角色人格、跨角色上下文隔离（`role_histories`）、5 类情绪 → 韵律叠加；
SAPI 与 edge 的音色/时延对比数据在 `results/audio_samples/metrics.json` 与 `results/persona_latency.json`。

## 复现

```powershell
# 时延基准（需 llama-server 与 app.py 已启动）
.\venv\Scripts\python tests\bench.py

# 延伸实验评测
.\venv\Scripts\python persona\tests\bench_persona.py
```

结果写入 `results/*.json`，报告中的数值均可据此复查。
