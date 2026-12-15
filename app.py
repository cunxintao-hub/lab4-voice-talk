# -*- coding: utf-8 -*-
"""Lab4 语音大模型交互系统: Flask + WebSocket + llama.cpp(llama-server) + TTS

链路: 浏览器录音 -> base64 -> WebSocket -> 转码 16kHz 单声道 -> 语音识别
      -> llama-server(OpenAI 兼容) -> TTS 合成 -> base64 -> 浏览器播放

说明: Flask-SocketIO 使用 threading 异步模式(配合 simple-websocket 提供 WebSocket 通道)。
      不采用 eventlet: 其在 Windows/Python3.9+ 下存在 greendns 解析失败与出站请求挂起等兼容问题。
"""
import os
import time
import wave
import json
import base64
import asyncio

import requests
import edge_tts
import speech_recognition as sr
from dotenv import load_dotenv
from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO, emit
from pydub import AudioSegment

# Vosk 为可选依赖: 未安装或模型缺失时自动回退到在线识别
try:
    from vosk import Model as VoskModel, KaldiRecognizer
except Exception:  # pragma: no cover
    VoskModel = None
    KaldiRecognizer = None

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'voice_llm_secret_2024')

socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')


class LlamaServerClient:
    """llama.cpp llama-server 客户端(OpenAI 兼容接口)"""

    def __init__(self):
        self.api_base = os.getenv('LLAMA_API_BASE', 'http://127.0.0.1:8080/v1')
        self.model = os.getenv('LLAMA_MODEL', 'qwen3.5-2b')
        self.conversation_history = []  # 对话历史(维护上下文)
        # 优化: 复用 TCP 连接(keep-alive) + 限制历史条数与回答长度 + 空闲自动重置
        self.session = requests.Session()
        self.history_max = int(os.getenv('HISTORY_MAX', '6'))          # 保留最近 N 条消息
        self.max_tokens = int(os.getenv('LLM_MAX_TOKENS', '120'))      # 限制回答长度
        self.idle_reset = float(os.getenv('HISTORY_IDLE_RESET', '300'))  # 空闲 N 秒后清空上下文
        self.last_active = time.time()

    def chat(self, user_input):
        """与 llama-server 大模型对话(带上下文, OpenAI 兼容格式)"""
        # 空闲过久(默认 5 分钟)视为新会话, 清空上下文, 避免旧话题拖慢首响
        if time.time() - self.last_active > self.idle_reset:
            self.conversation_history = []
        self.last_active = time.time()

        self.conversation_history.append({"role": "user", "content": user_input})
        self.conversation_history = self.conversation_history[-self.history_max:]
        try:
            response = self.session.post(
                f"{self.api_base}/chat/completions",
                json={
                    "model": self.model,  # llama-server 默认接受任意模型名
                    "messages": self.conversation_history,
                    "stream": False,      # 非流式响应(简化版)
                    "temperature": 0.7,
                    "max_tokens": self.max_tokens,
                },
                timeout=120,
            )
            response.raise_for_status()
            ai_response = response.json()["choices"][0]["message"]["content"]
            self.conversation_history.append({"role": "assistant", "content": ai_response})
            self.conversation_history = self.conversation_history[-self.history_max:]
            return ai_response
        except Exception as e:
            print(f"大模型对话错误: {str(e)}")
            # 失败时回滚本轮用户消息, 避免污染上下文
            self.conversation_history.pop()
            # 前端只展示可读的兜底提示, 详细异常留在终端日志中
            return "大模型服务暂时不可用：请确认 llama-server 已在 127.0.0.1:8080 启动, 然后重试。"

    def set_model(self, model_name):
        """切换模型(切换后上下文失效, 清空历史)"""
        if model_name and model_name != self.model:
            self.model = model_name
            self.conversation_history = []


class TextToSpeechService:
    """TTS 引擎抽象, 通过 .env 的 TTS_ENGINE 切换:
       - sapi (默认): Windows SAPI5 本地合成(中文音色), 约 0.1s/句, 离线可用
       - edge: 微软 edge-tts 在线合成(晓晓等神经音色), 音质更好但约 1~3s/句, 依赖外网
    """

    def __init__(self):
        self.name = os.getenv('TTS_ENGINE', 'sapi').strip().lower()
        if self.name not in ('sapi', 'edge'):
            self.name = 'sapi'
        self._sapi_voice = None  # COM 对象必须与创建线程绑定, 首次调用时惰性初始化

    def generate_audio(self, text, voice="zh-CN-XiaoxiaoNeural", rate=0, volume=100, engine=None):
        """生成语音, 返回 (base64 音频, mime 类型); 失败返回 (None, None)

        rate: 语速档位 -10~10(SAPI 的 Rate 属性直接可用; edge 侧放大为 -100%~+100%)
        volume: 音量 0~100(SAPI 的 Volume 属性; edge 侧映射为 -100%~0%)
        两者由前端滑块传入, 缺省 0 / 100 即系统默认听感。
        """
        rate = max(-10, min(10, int(rate)))
        volume = max(0, min(100, int(volume)))
        engine = (engine or self.name).strip().lower()
        if engine not in ('sapi', 'edge'):
            engine = self.name
        if engine == 'sapi':
            return self._gen_sapi(text, rate, volume)
        return self._gen_edge(text, voice, rate, volume)

    def _gen_sapi(self, text, rate=0, volume=100):
        try:
            import comtypes.client
            import uuid

            if self._sapi_voice is None:
                comtypes.CoInitialize()
                self._sapi_voice = comtypes.client.CreateObject("SAPI.SpVoice")

            path = os.path.abspath(f"static/audio/_tts_{uuid.uuid4().hex[:8]}.wav")
            stream = comtypes.client.CreateObject("SAPI.SpFileStream")
            stream.Format.Type = 22  # SAFT22kHz16BitMono
            stream.Open(path, 3)     # SSFMCreateForWrite
            self._sapi_voice.AudioOutputStream = stream
            self._sapi_voice.Rate = rate       # -10(最慢) ~ 10(最快)
            self._sapi_voice.Volume = volume   # 0 ~ 100
            self._sapi_voice.Speak(text)  # 同步调用: 返回即合成完毕
            stream.Close()
            self._sapi_voice.AudioOutputStream = None

            with open(path, 'rb') as f:
                audio = base64.b64encode(f.read()).decode('utf-8')
            os.remove(path)
            return audio, 'audio/wav'
        except Exception as e:
            print(f"SAPI TTS 错误: {str(e)}")
            return None, None

    def _gen_edge(self, text, voice, rate=0, volume=100):
        async def _gen():
            # edge-tts 的 rate / volume 必须带正负号
            communicate = edge_tts.Communicate(
                text, voice,
                rate=f"{rate * 10:+d}%",
                volume=f"{(volume - 100):+d}%")
            audio_bytes = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
            return audio_bytes

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            audio_bytes = loop.run_until_complete(_gen())
            loop.close()
            return base64.b64encode(audio_bytes).decode('utf-8'), 'audio/mp3'
        except Exception as e:
            print(f"TTS 生成错误: {str(e)}")
            return None, None


# 实例化服务
llm_client = LlamaServerClient()
tts_service = TextToSpeechService()


def tts_params(data):
    """从前端载荷取语速/音量(滑块), 缺省或非法值回落到系统默认听感。"""
    try:
        rate = int(data.get('rate') or 0)
        volume = int(data.get('volume') or 100)
    except (TypeError, ValueError):
        rate, volume = 0, 100
    return rate, volume

# 初始化 Vosk 离线语音识别模型(models/ 目录存在则优先本地离线识别, 课堂无外网也可用)
VOSK_MODEL_DIR = os.getenv('VOSK_MODEL_DIR', os.path.join('models', 'vosk-model-small-cn-0.22'))
vosk_model = None
try:
    if VoskModel is not None and os.path.isdir(VOSK_MODEL_DIR):
        vosk_model = VoskModel(VOSK_MODEL_DIR)
        print(f"Vosk 离线识别模型已加载: {VOSK_MODEL_DIR}")
    else:
        print("未检测到 Vosk 模型, 语音识别将回退到在线 API")
except Exception as e:
    print(f"Vosk 模型加载失败, 将回退 Google 在线识别: {e}")


def recognize_speech(wav_path):
    """语音识别: 优先 Vosk 本地离线识别, 回退 Google Web Speech API(需联网)"""
    if vosk_model is not None:
        try:
            wf = wave.open(wav_path, 'rb')
            rec = KaldiRecognizer(vosk_model, 16000)
            rec.AcceptWaveform(wf.readframes(wf.getnframes()))
            wf.close()
            text = (json.loads(rec.FinalResult()).get('text') or '').replace(' ', '')
            # 离线模型可用时以它的结果为准(可能为空), 由上层提示"没听清";
            # 不因识别为空就回退在线接口, 否则断网时会抛 RequestError 掩盖真实原因
            return text
        except Exception as e:
            print(f"Vosk 识别异常, 回退 Google: {e}")

    # 回退 Google Web Speech API(需联网)
    r = sr.Recognizer()
    with sr.AudioFile(wav_path) as source:
        audio_data = r.record(source)
    return r.recognize_google(audio_data, language='zh-CN')


def has_speech_signal(audio, threshold_dbfs=-45.0):
    """轻量 VAD: 用整段音频的峰值电平(max_dBFS)判断是否含有效人声。

    说明: 若用平均电平(dBFS), 说完停顿一两秒再点停止会被尾部静音拉低而误判为静音;
          改用峰值后, 只要有一处达到阈值就认为有说话。纯静音/麦克风无声的峰值
          通常低于 -55 dBFS, 正常说话在 -30 ~ -10 dBFS。
          阈值可通过 .env 的 VAD_THRESHOLD_DBFS 调整, 关闭检测设为 -100。
    """
    try:
        peak = audio.max_dBFS
    except Exception:
        return True
    if peak is None or peak == float('-inf'):  # 全静音时 pydub 返回 -inf/None
        return False
    return peak > threshold_dbfs


# ----------------------------- 路由 -----------------------------
@app.route('/')
def index():
    """渲染前端页面"""
    return render_template('index.html')


@app.route('/health')
def health():
    """REST 健康检查(含 llama-server 连通性)"""
    try:
        base = os.getenv('LLAMA_API_BASE', 'http://127.0.0.1:8080/v1')
        r = requests.get(f"{base.rsplit('/v1', 1)[0]}/health", timeout=5)
        llm_ok = (r.status_code == 200)
    except Exception:
        llm_ok = False
    return jsonify({
        'flask': 'ok',
        'llama_server': 'ok' if llm_ok else 'unreachable',
        'tts_engine': tts_service.name,
        'asr': 'vosk' if vosk_model is not None else 'google-online',
    })


# ------------------------- WebSocket 事件 -------------------------
@socketio.on('connect')
def handle_connect():
    """客户端连接成功"""
    print(f"客户端 {request.sid} 已连接")
    emit('connection_status', {'status': 'connected', 'message': '连接成功'})


@socketio.on('disconnect')
def handle_disconnect():
    """客户端断开连接"""
    print(f"客户端 {request.sid} 已断开")


@socketio.on('text_message')
def handle_text_message(data):
    """处理文本消息(前端输入文字)"""
    user_text = (data.get('text') or '').strip()
    if not user_text:
        emit('ai_response', {'text': '请输入有效内容', 'audio_base64': None})
        return

    t_start = time.perf_counter()

    # 0. 按前端选择切换模型, 并读取语速/音量滑块
    llm_client.set_model(data.get('model'))
    tts_rate, tts_volume = tts_params(data)

    # 1. 调用大模型获取回复
    t_llm0 = time.perf_counter()
    ai_text = llm_client.chat(user_text)
    t_llm = time.perf_counter() - t_llm0

    # 2. 生成语音(内部按 TTS_ENGINE 选择本地 SAPI 或在线 edge; 语速/音量来自前端滑块)
    t_tts0 = time.perf_counter()
    audio_base64, mime = tts_service.generate_audio(ai_text, rate=tts_rate, volume=tts_volume,
                                                    engine=data.get('tts_engine'))
    t_tts = time.perf_counter() - t_tts0
    total = time.perf_counter() - t_start

    # 3. 向客户端发送响应(附各阶段耗时, 便于实验测量语音链路时延)
    timings = {'llm_ms': round(t_llm * 1000, 1),
               'tts_ms': round(t_tts * 1000, 1),
               'total_ms': round(total * 1000, 1)}
    print(f"[时延] 文本链路 LLM={timings['llm_ms']}ms TTS={timings['tts_ms']}ms "
          f"总计={timings['total_ms']}ms")
    emit('ai_response', {
        'text': ai_text,
        'audio_base64': audio_base64,
        'mime': mime,
        'timings': timings,
    })


@socketio.on('voice_message')
def handle_voice_message(data):
    """处理语音消息(前端语音转 base64 发送)"""
    voice_base64 = data.get('voice_base64', '')
    if not voice_base64:
        emit('ai_response', {'text': '语音数据为空', 'audio_base64': None})
        return

    temp_audio_path = os.path.join('static', 'audio', 'temp.wav')
    t_start = time.perf_counter()
    try:
        # 0. 按前端选择切换模型, 并读取语速/音量滑块
        llm_client.set_model(data.get('model'))
        tts_rate, tts_volume = tts_params(data)

        # 1. base64 解码为音频文件
        voice_bytes = base64.b64decode(voice_base64)
        os.makedirs(os.path.dirname(temp_audio_path), exist_ok=True)
        with open(temp_audio_path, 'wb') as f:
            f.write(voice_bytes)

        # 2. 音频格式转换(确保 SpeechRecognition 支持, 单声道 16kHz 提升识别率)
        t_conv0 = time.perf_counter()
        audio = AudioSegment.from_file(temp_audio_path)
        # Vosk/Kaldi 只接受 16-bit PCM: 浏览器录的 webm/opus 解码后是 32-bit float,
        # 必须显式降为 16 位, 否则 Vosk 会把浮点数据当整数解析, 识别结果为空或随机单字
        audio = (audio.set_channels(1).set_frame_rate(16000).set_sample_width(2))
        audio.export(temp_audio_path, format="wav", codec="pcm_s16le")
        t_conv = time.perf_counter() - t_conv0

        # 2.5 录音诊断: 打印时长与电平, 便于区分"麦克风没声音"与"识别不准"
        avg_db = round(audio.dBFS, 1) if audio.dBFS is not None else None
        peak_db = round(audio.max_dBFS, 1)
        print(f"[录音] 时长={len(audio) / 1000:.2f}s 平均={avg_db}dBFS 峰值={peak_db}dBFS")

        # VAD: 峰值过低视为静音/麦克风无声, 直接拒绝, 避免把噪声当问题送进大模型
        vad_thr = float(os.getenv('VAD_THRESHOLD_DBFS', '-45'))
        if not has_speech_signal(audio, vad_thr):
            print(f"[VAD] 峰值 {peak_db} dBFS 低于阈值 {vad_thr}, 判定为无有效语音")
            emit('ai_response', {'text': '未检测到有效语音（录音音量偏低）：请靠近麦克风、'
                                         '稍大声完整说一句再停止录音，或调高系统麦克风音量',
                                 'audio_base64': None})
            return

        # 3. 语音识别(优先本地 Vosk 离线, 回退 Google 在线识别)
        t_asr0 = time.perf_counter()
        user_text = recognize_speech(temp_audio_path)
        t_asr = time.perf_counter() - t_asr0
        print(f"语音识别结果: {user_text}")

        # 识别结果过短(常见于音量低、只说半句)时不要送进大模型, 直接要求重录
        if len(user_text.strip()) < 2:
            print(f"[ASR] 结果过短({user_text!r}), 视为未听清")
            # 保留服务端收到的原始录音(最多 5 个), 便于回放确认是"录错"还是"识别错"
            try:
                dbg = os.path.join('results', 'asr_debug')
                os.makedirs(dbg, exist_ok=True)
                dst = os.path.join(dbg, time.strftime('%H%M%S') + '_raw.wav')
                with open(temp_audio_path, 'rb') as s, open(dst, 'wb') as d:
                    d.write(s.read())
                for f in sorted(x for x in os.listdir(dbg) if x.endswith('.wav'))[:-5]:
                    os.remove(os.path.join(dbg, f))
                print(f"[ASR] 原始录音已保存: {dst}")
            except Exception as e:
                print(f"[ASR] 保存原始录音失败: {e}")
            emit('ai_response', {'text': f'没听清（只识别到“{user_text}”），请靠近麦克风、'
                                         '完整说一句再试。原始录音已保存到 results/asr_debug/',
                                 'audio_base64': None,
                                 'recognized_text': user_text})
            return

        # 4. 大模型交互 + TTS 生成
        t_llm0 = time.perf_counter()
        ai_text = llm_client.chat(user_text)
        t_llm = time.perf_counter() - t_llm0
        t_tts0 = time.perf_counter()
        audio_base64, mime = tts_service.generate_audio(ai_text, rate=tts_rate, volume=tts_volume,
                                                        engine=data.get('tts_engine'))
        t_tts = time.perf_counter() - t_tts0
        total = time.perf_counter() - t_start

        # 5. 响应客户端(附各阶段耗时, 用于测量语音链路各环节时延)
        timings = {'convert_ms': round(t_conv * 1000, 1),
                   'asr_ms': round(t_asr * 1000, 1),
                   'llm_ms': round(t_llm * 1000, 1),
                   'tts_ms': round(t_tts * 1000, 1),
                   'total_ms': round(total * 1000, 1)}
        print(f"[时延] 语音链路 转码={timings['convert_ms']}ms ASR={timings['asr_ms']}ms "
              f"LLM={timings['llm_ms']}ms TTS={timings['tts_ms']}ms 总计={timings['total_ms']}ms")
        emit('ai_response', {
            'text': ai_text,
            'audio_base64': audio_base64,
            'mime': mime,
            'recognized_text': user_text,  # 返回识别结果给前端显示
            'timings': timings,
        })

    except sr.UnknownValueError:
        emit('ai_response', {'text': '未能识别语音, 请重试', 'audio_base64': None})
    except sr.RequestError as e:
        emit('ai_response', {'text': f'语音识别服务异常: {str(e)}', 'audio_base64': None})
    except Exception as e:
        emit('ai_response', {'text': f'语音处理失败: {str(e)}', 'audio_base64': None})
    finally:
        if os.path.exists(temp_audio_path):
            os.remove(temp_audio_path)


if __name__ == '__main__':
    host = os.getenv('FLASK_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_PORT', '5000'))
    debug = os.getenv('FLASK_DEBUG', 'false') == 'true'
    print(f"启动服务: http://{host}:{port}")
    socketio.run(app, host=host, port=port, debug=debug,
                 use_reloader=False,          # 禁用热重载: 线程模式下的重载会导致状态丢失
                 allow_unsafe_werkzeug=True)  # threading 模式需要显式允许 Werkzeug 开发服务器