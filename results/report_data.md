# Lab4 报告撰写数据台账（真实测量数据，供填表使用）

## 基本信息
- 课程名称：AIoT 智能体系统设计（综合课程设计）；班级：设计学（工业设计）
- 实验名称：TRAE IDE 开发语音大模型交互项目实验（含延伸实验：多角色语音人格与情感化 TTS）
- 姓名：陶存心；学号：24S039071；指导教师：曾国坤；实验日期：2026-12-15
- 组员及分工：个人独立完成（后端管线与 llama-server 联调、前端界面与录音链路、语音识别/TTS 调试、时延测量与报告撰写、延伸实验角色人格与评测）

## 环境（表1，实测）
| 类别 | 名称与版本 | 用途 |
|---|---|---|
| 操作系统 | Windows 11 (10.0.26300) | 运行环境 |
| 推理框架 | llama.cpp b13304（llama-server 1.1.1-dev，Clang 22.1.8 构建） | 本地大模型推理服务，127.0.0.1:8080 |
| 大模型 | Qwen3.5-2B-Q4_K_M.gguf（1.28 GB，Q4_K_M 量化） | 对话生成 |
| 编程语言/环境 | Python 3.12.10（项目独立 venv） | 后端与测试脚本 |
| Web 框架 | Flask 3.1.3 + Flask-SocketIO 5.7.2（threading 模式 + simple-websocket 1.1.0） | HTTP 页面与 WebSocket 实时通信 |
| 语音识别 | Vosk 0.3.45 + vosk-model-small-cn-0.22（42 MB 离线中文模型）；SpeechRecognition 3.18.0 作在线回退 | 语音转文字 |
| 语音合成 | Windows SAPI5（Huihui 女声 / Kangkang 男声，comtypes 1.5.0）；edge-tts 7.4.2（晓晓/云扬/晓伊/云健） | 文字转语音 |
| 音频处理 | ffmpeg 9.1-essentials（gyan.dev）+ pydub 0.25.1 | 统一转 16 kHz 单声道 WAV |
| 硬件 | AMD Ryzen 7 4800H（8 核 16 线程），16 GB 内存 | CPU 推理、无 GPU 加速 |

## 主项目时延（results/bench_core_opt.json，3 轮 × 3 问题）
文本链路：LLM 均值 4347.3 ms（595.1~7567.3）· TTS 157.7 ms（70.1~373.8）· 服务端总计 4505.1 ms · 浏览器墙钟 4901.2 ms
语音链路：转码 10.0 ms · ASR 1452.3 ms（1371.3~1534.0）· LLM 4929.0 ms（3166.3~7406.7）· TTS 132.0 ms（73.4~220.5）· 服务端总计 6524.6 ms（4709.1~9142.1）· 浏览器墙钟 6969.1 ms

## 优化前基线（results/bench_core.json，同协议，优化前代码）
文本：LLM 6021.0 ms（609.3~14749.6）· TTS 215.7 ms · 总计 6236.8 ms · 墙钟 6785.3 ms
语音：转码 9.1 · ASR 1442.6 · LLM 5206.0 · TTS 121.1 · 总计 6780.0 ms · 墙钟 7190.4 ms
→ 优化后文本链路均值下降约 28%（6237→4505 ms），LLM 均值下降约 28%（6021→4347 ms）；语音链路受 ASR（1.45 s）与 LLM 生成长度影响，总计 6780→6525 ms。

## 功能测试（表6，均有截图）
1 文本聊天 → screenshots/core_text.png（1.1~1.6 s 返回文本+语音）
2 语音识别 → screenshots/core_voice.png（识别"今天天气怎么样"，识别文本回填到语音气泡）
3 语音播放 → 与 1/2 同图（SAPI 返回 audio/wav，浏览器自动播放；失败回退手动播放按钮）
4 连接状态 → screenshots/core_disconnected.png（关闭 Flask 后 20~25 s 心跳超时，状态点变红+"已断开"）；screenshots/core_llama_down.png（llama-server 停机时回复"大模型服务暂时不可用…"）
5 权限拒绝 → screenshots/core_mic_denied.png（"麦克风权限被拒绝, 请在浏览器设置中允许麦克风访问"）
6 响应式适配 → screenshots/core_mobile.png（390×844，头部改为纵向排列，无溢出）

## 优化项（表8）
1 上下文裁剪 + 空闲重置：HISTORY_MAX=6、HISTORY_IDLE_RESET=300 s → LLM 均值 6021→4347 ms
2 requests.Session 复用 keep-alive → 去掉每轮 TCP/TLS 建连开销
3 LLM_MAX_TOKENS=120 → 抑制超长回答导致的 15 s 尾延迟（基线最大 14749 ms → 优化后 7567 ms）
4 能量法 VAD（VAD_THRESHOLD_DBFS=-42）：2 s 静音 wav 测试 → 直接回复"未检测到有效语音(音量过低或静音), 请重试"，results/vad_test.json，不触发 ASR/LLM/TTS
5 前端识别结果回填修复（lastVoiceEl）→ 语音气泡下正确显示识别文本；.user-message .recognized-text 改浅色提升可读性
6 大模型异常友好提示（原文为 WinError 10061 原始堆栈）→ 统一提示文案，详细异常仅写终端日志

## 问题记录（表9）
1 models/vosk-cn.zip 下载不完整（13.05 MB，tar 报 Truncated input file）→ 从 alphacephei 直连仅 6.5 KB/s，改从 hf-mirror 下载 vosk-model-small-cn（43.9 MB，1.7 MB/s），解压后重命名为 vosk-model-small-cn-0.22
2 eventlet 在 Windows/Python3.12 下 greendns 解析失败与出站请求挂起 → 改用 Flask-SocketIO threading 模式 + simple-websocket（代码注释已记录）
3 LLAMA_API_BASE 用 localhost 时每请求多等约 2 s（IPv6 超时回退）→ 改为 127.0.0.1
4 识别结果不显示：原 app.js 在 addAIMessage 之后用 lastElementChild 取"最后一条用户消息"，实际取到 AI 气泡 → 改为录音时先插入语音气泡并保存 lastVoiceEl
5 edge-tts 抖动：日志出现 503 与 close code 1006，单次 TTS 达 36.2 s（persona_latency.json 中为离群值）→ 记录并在报告中标注；课堂演示以 SAPI 为主
6 PowerShell 管道下 python 标准输出块缓冲，Tee 日志缺行 → 以 python -u 启动，日志即时落盘

## 延伸实验（第九节）
角色配置（persona/roles.py）：sweet_girl 小甜🌸 #f78fb3 / calm_mentor 老陈🧔 #4a69bd / kid 豆豆🧒 #f6b93b / storyteller 说书人📖 #6c5ce7；每人 rate/pitch 与 edge_voice、sapi_keyword 见文件；情绪表 5 类（平静0/0、开心+10%/+8Hz、低落-8%/-6Hz、不满+8%/+10Hz、惊讶+6%/+12Hz），优先级 不满→低落→惊讶→开心。
上下文隔离：role_histories={role: [...]}，每角色保留最近 8 条，system prompt 每轮临时置顶不入历史；切换模型 clear()。

角色一致性（results/persona_consistency.json，最新一轮原文）：
- 小甜「我今天好累」→ 情绪 sad，韵律 rate=2/pitch=2，"抱抱呀！摸摸头，累坏啦？🥺 …要不先喝杯温水…"（52 字）
- 老陈「什么是 WebSocket？」→ neutral，rate=-5/pitch=-8，先结论后 3 条理由（141 字）
- 豆豆「为什么天空是蓝色的？」→ neutral，rate=15/pitch=15，用棉花糖/小太阳比喻（69 字）
- 说书人「给我讲讲人工智能」→ neutral，rate=-8/pitch=-12，"话说人工智能，乃机器之心……"（103 字）
- 跨角色隔离：对小甜说"我叫小林"→她记住；再问老陈"我叫什么名字？"→ 回答未出现"小林"（mentor_leaked=false）；小甜复问仍记得"小林"
- 非法角色 not_exist_role → 服务端回退 sweet_girl，不报错

音色与韵律客观测量（results/audio_samples/metrics.json，同一句 21~22 字）：
SAPI：小甜 5.96 s / 3.53 字·s⁻¹；老陈 8.19 s / 2.56；豆豆 5.19 s / 4.04；说书人 8.53 s / 2.58；TTS 41.7~46.0 ms
edge：小甜 5.23 s / 4.01；老陈 5.69 s / 3.69；豆豆 5.02 s / 4.19；说书人 6.72 s / 3.27；TTS 2152.8~2746.7 ms
→ SAPI 仅 Rate(-10~10) 且音高靠换音色近似（int(rate/5)，|rate|<5 会被归零）；edge 支持 rate/pitch/volume 三参数，音高变化明显但依赖外网。

延伸实验时延（results/persona_latency.json，3 轮 × 3 问题取均值）：
- SAPI·小甜 ASR 1476.5 / LLM 3041.1 / TTS 81.2 / 端到端 4609.4 ms
- SAPI·老陈 ASR 1466.0 / LLM 3427.7 / TTS 93.5 / 端到端 4998.2 ms
- edge·小甜 ASR 1448.6 / LLM 3417.8 / TTS 6351.4（含一次 36.2 s 失败重试离群）/ 端到端 11228.6 ms
- edge·说书人 ASR 1413.7 / LLM 2491.7 / TTS 2830.0 / 端到端 6746.2 ms
MOS：本人无法主观听音评分，报告只填客观代理指标（语速/时长/时延），主观评分栏标注"待 5 名试听者现场打分"，并附 results/audio_samples/ 8 个音频供试听。

## 截图与插图清单（results/）
- figures/fig1_tree.png 目录结构（终端 tree 节选）
- figures/fig2_dataflow.png 数据流图（含实测耗时）
- figures/fig3_log_core.png 主项目时延日志节选
- figures/fig4_log_persona.png 延伸实验角色/情绪日志节选
- screenshots/core_text.png · core_voice.png · core_mobile.png · core_mic_denied.png · core_disconnected.png · core_llama_down.png
- screenshots/persona_mentor.png · persona_sweet_emotion.png · persona_preview.png · persona_voice.png

## 补充功能实测（老师步骤7 两项 + 试听走 edge，results/feature_check.json）
语速/音量滑块（SAPI，同一句 17 字）：
- rate -10 / -5 / 0 / +5 / +10 → 13.86 / 7.99 / 4.61 / 2.67 / 1.55 s（1.23 / 2.13 / 3.69 / 6.37 / 10.99 字·s⁻¹）
- 音量 30 / 60 / 100 → -45.6 / -38.1 / -28.1 dBFS
- Socket.IO 带 rate=-5、volume=70：LLM 1753.8 ms、TTS 446.8 ms、总计 2200.6 ms，返回音频 825 KB
聊天记录 localStorage（screenshots/core_localstorage.png）：
- 刷新后恢复 2 条消息 + 滑块值（语速 5、音量 60），系统提示"已恢复本机保存的 2 条聊天记录"
试听走 edge（screenshots/persona_preview_edge.png）：
- 小甜 2092.7 ms / 5.23 s；老陈 2439.8 ms / 5.69 s；豆豆 2244.4 ms / 5.02 s；说书人 2572.5 ms / 6.72 s
- SAPI 对照：小甜 88.3 ms / 5.96 s（无音高）
- 页面实测消息："试听：你好，我是小甜… rate=10, pitch=8Hz（edge TTS 3375 ms）"

## 输出与工具链
- 模板：d:\桌面\作业\4\Lab 4 实验报告样板（空白）.docx（127 段 / 10 表，表0 基本信息 6×4、表1 环境 6×3、表2 文件 6×3、表3 配置 7×3、表4 WS 6×4、表5 启动 5×3、表6 测试 7×5、表7 时延 7×4、表8 优化 6×3、表9 问题 5×3）
- 正文占位为"＿＿＿＿"段落（P8~P11 等），需替换为正文；灰色提示段落（以"提示："开头）应删除
- 输出：d:\桌面\陶存心作业\文档4\实验报告四 - TRAE IDE 开发语音大模型交互项目实验.pdf（docx 同名同目录）
- docx→PDF：WPS COM `New-Object -ComObject KWPS.Application`；`$doc.SaveAs([ref]$dst,[ref]17)`（Word COM 在本机 RPC 不可用）
- 模板表格现有空行不足时可 add_row() 追加
