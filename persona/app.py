# -*- coding: utf-8 -*-
"""Extend Lab 4：多角色语音人格 + 情感化 TTS。

链路: 选择角色 -> 前端携带 role -> 后端取角色人格/音色/基准韵律
      -> 按角色历史调用 llama-server -> 情绪识别 -> 角色基准 + 情绪增量
      -> TTS 合成 -> 前端播放并标注“角色 · 情绪”
"""
import os
import time
import json
import wave
import base64
import asyncio

import requests
import speech_recognition as sr
from pydub import AudioSegment
from dotenv import load_dotenv
from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO, emit
import edge_tts

from roles import (ROLES, DEFAULT_ROLE, get_role,
                   build_voice_params, public_roles)

# Vosk 为可选依赖: 未安装或模型缺失时自动回退到在线识别
try:
    from vosk import Model as VoskModel, KaldiRecognizer
except Exception:  # pragma: no cover
    VoskModel = None
    KaldiRecognizer = None

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'persona_secret')
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

MAX_HISTORY = 8  # 每个角色保留的最近对话条数


def normalize_role(role_id):
    """非法或缺失的角色统一回退到默认角色。"""
    return role_id if role_id in ROLES else DEFAULT_ROLE


class LlamaServerClient:
    """按角色隔离上下文的 llama-server 客户端。"""

    def __init__(self):
        self.api_base = os.getenv('LLAMA_API_BASE', 'http://127.0.0.1:8080/v1')
        self.model = os.getenv('LLAMA_MODEL', 'qwen3.5-2b')
        self.role_histories = {}  # {role_id: [消息, ...]}

    def chat(self, user_input, role_id):
        role = get_role(role_id)
        history = self.role_histories.setdefault(role_id, [])
        history.append({"role": "user", "content": user_input})
        # system prompt 每轮临时置于最前, 不进入历史, 保证人格不被截断
        messages = ([{"role": "system", "content": role["system_prompt"]}]
                    + history[-MAX_HISTORY:])
        try:
            resp = requests.post(
                f"{self.api_base}/chat/completions",
                json={"model": self.model, "messages": messages,
                      "stream": False, "temperature": 0.7,
                      "max_tokens": int(os.getenv('LLM_MAX_TOKENS', '160'))},
                timeout=120)
            resp.raise_for_status()
            ai_text = resp.json()["choices"][0]["message"]["content"].strip()
            history.append({"role": "assistant", "content": ai_text})
            self.role_histories[role_id] = history[-MAX_HISTORY:]
            return ai_text
        except Exception as e:
            print(f"大模型对话错误: {e}")
            self.role_histories[role_id] = history[:-1]  # 回滚本轮用户消息
            return "大模型服务暂时不可用：请确认 llama-server 已在 127.0.0.1:8080 启动，然后重试。"

    def set_model(self, model_name):
        if model_name and model_name != self.model:
            self.model = model_name
            self.role_histories.clear()  # 切换模型后所有角色的上下文失效


class TextToSpeechService:
    """SAPI 本地合成(离线、快) / edge 在线合成(音质好、支持音高)。"""

    def __init__(self):
        self.name = os.getenv('TTS_ENGINE', 'sapi').strip().lower()
        if self.name not in ('sapi', 'edge'):
            self.name = 'sapi'
        self._sapi_voice = None

    def generate_audio(self, text, voice, rate, pitch, volume, sapi_keyword, engine=None):
        """engine 缺省时使用 .env 的 TTS_ENGINE; 显式传入用于 SAPI/edge 对比测试。"""
        engine = (engine or self.name).strip().lower()
        if engine == 'edge':
            return self._gen_edge(text, voice, rate, pitch, volume)
        return self._gen_sapi(text, sapi_keyword, rate)

    def _gen_sapi(self, text, keyword, rate):
        """SAPI 只支持 Rate(-10~10), 音高差异通过切换系统音色近似。"""
        try:
            import comtypes.client
            if self._sapi_voice is None:
                comtypes.CoInitialize()
                self._sapi_voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voices = self._sapi_voice.GetVoices()
            for i in range(voices.Count):
                desc = voices.Item(i).GetDescription()
                if keyword and keyword.lower() in desc.lower():
                    self._sapi_voice.Voice = voices.Item(i)
                    break
            self._sapi_voice.Rate = max(-10, min(10, int(rate / 5)))
            import uuid
            name = f"_tts_{uuid.uuid4().hex[:8]}.wav"
            path = os.path.abspath(os.path.join("static/audio", name))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            stream = comtypes.client.CreateObject("SAPI.SpFileStream")
            stream.Format.Type = 22  # 22kHz 16bit 单声道
            stream.Open(path, 3)
            self._sapi_voice.AudioOutputStream = stream
            self._sapi_voice.Speak(text)
            stream.Close()
            self._sapi_voice.AudioOutputStream = None
            with open(path, 'rb') as f:
                audio = base64.b64encode(f.read()).decode('utf-8')
            os.remove(path)
            return audio, 'audio/wav'
        except Exception as e:
            print(f"SAPI TTS 错误: {e}")
            return None, None

    def _gen_edge(self, text, voice, rate, pitch, volume):
        """edge-tts 的 rate/pitch/volume 必须带正负号。"""
        async def _run():
            communicate = edge_tts.Communicate(
                text, voice,
                rate=f"{rate:+d}%",
                pitch=f"{pitch:+d}Hz",
                volume=f"{volume:+d}%")
            data = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    data += chunk["data"]
            return data

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            audio_bytes = loop.run_until_complete(_run())
            loop.close()
            return base64.b64encode(audio_bytes).decode('utf-8'), 'audio/mp3'
        except Exception as e:
            print(f"edge TTS 错误: {e}")
            return None, None


llm_client = LlamaServerClient()
tts_service = TextToSpeechService()

# ---------- 语音识别（沿用 Lab 4：Vosk 优先，Google 兜底） ----------
VOSK_MODEL_DIR = os.getenv('VOSK_MODEL_DIR', os.path.join('models', 'vosk-model-small-cn-0.22'))
vosk_model = None
try:
    if VoskModel is not None and os.path.isdir(VOSK_MODEL_DIR):
        vosk_model = VoskModel(VOSK_MODEL_DIR)
        print(f"Vosk 离线识别模型已加载: {VOSK_MODEL_DIR}")
    else:
        print("未检测到 Vosk 模型，语音识别将回退在线 API")
except Exception as e:
    print(f"Vosk 加载失败，将回退 Google：{e}")


def recognize_speech(wav_path):
    if vosk_model is not None:
        try:
            wf = wave.open(wav_path, 'rb')
            rec = KaldiRecognizer(vosk_model, 16000)
            rec.AcceptWaveform(wf.readframes(wf.getnframes()))
            wf.close()
            result = json.loads(rec.FinalResult()).get('text') or ''
            text = result.replace(' ', '')
            # 离线模型可用时以它的结果为准(可能为空), 由上层提示"没听清"
            return text
        except Exception as e:
            print(f"Vosk 识别异常，回退 Google：{e}")
    r = sr.Recognizer()
    with sr.AudioFile(wav_path) as source:
        audio_data = r.record(source)
    return r.recognize_google(audio_data, language='zh-CN')


def has_speech_signal(audio, threshold_dbfs=-45.0):
    """轻量 VAD：按峰值电平(max_dBFS)判定，避免尾部静音把平均值拉低而误拒。"""
    try:
        peak = audio.max_dBFS
    except Exception:
        return True
    if peak is None or peak == float('-inf'):
        return False
    return peak > threshold_dbfs


def reply(user_text, role_id, engine=None):
    """统一回复管线：大模型 -> 情绪识别 -> 角色/情绪韵律 -> TTS。"""
    t0 = time.perf_counter()
    ai_text = llm_client.chat(user_text, role_id)
    t_llm = time.perf_counter() - t0

    (voice, rate, pitch, volume,
     sapi_keyword, emotion) = build_voice_params(role_id, ai_text)
    t1 = time.perf_counter()
    audio_base64, mime = tts_service.generate_audio(
        ai_text, voice, rate, pitch, volume, sapi_keyword, engine=engine)
    t_tts = time.perf_counter() - t1
    role = get_role(role_id)

    timings = {'llm_ms': round(t_llm * 1000, 1),
               'tts_ms': round(t_tts * 1000, 1),
               'total_ms': round((time.perf_counter() - t0) * 1000, 1)}
    print(f"[时延] 角色={role_id} 情绪={emotion} 韵律(rate={rate}, pitch={pitch}) "
          f"LLM={timings['llm_ms']}ms TTS={timings['tts_ms']}ms 总计={timings['total_ms']}ms")
    return {
        "text": ai_text,
        "audio_base64": audio_base64,
        "mime": mime,
        "role": role_id,
        "role_name": role["name"],
        "emotion": emotion,
        "voice_params": {"rate": rate, "pitch": pitch, "volume": volume,
                         "voice": voice, "sapi_keyword": sapi_keyword},
        "timings": timings,
    }


# ---------- 路由 ----------
@app.route('/')
def index():
    return render_template('index.html',
                           roles=public_roles(),
                           default_role=DEFAULT_ROLE)


@app.route('/health')
def health():
    try:
        base = os.getenv('LLAMA_API_BASE', 'http://127.0.0.1:8080/v1').rsplit('/v1', 1)[0]
        r = requests.get(f"{base}/health", timeout=5)
        ok = r.status_code == 200
    except Exception:
        ok = False
    status = 'ok' if ok else 'unreachable'
    return jsonify({'flask': 'ok', 'llama_server': status,
                    'tts_engine': tts_service.name,
                    'asr': 'vosk' if vosk_model is not None else 'google-online',
                    'roles': list(ROLES.keys())})


# ---------- WebSocket 事件 ----------
@socketio.on('connect')
def handle_connect():
    emit('connection_status', {'status': 'connected'})


@socketio.on('text_message')
def handle_text_message(data):
    text = (data.get('text') or '').strip()
    if not text:
        return
    role_id = normalize_role(data.get('role'))
    llm_client.set_model(data.get('model'))
    emit('ai_response', reply(text, role_id, data.get('tts_engine')))


@socketio.on('voice_message')
def handle_voice_message(data):
    role_id = normalize_role(data.get('role'))
    voice_base64 = data.get('voice_base64', '')
    if not voice_base64:
        emit('ai_response', {'text': '语音数据为空', 'audio_base64': None})
        return
    tmp = "static/audio/temp.wav"
    t_start = time.perf_counter()
    try:
        llm_client.set_model(data.get('model'))
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        with open(tmp, 'wb') as f:
            f.write(base64.b64decode(voice_base64))
        t_conv0 = time.perf_counter()
        # Vosk/Kaldi 只接受 16-bit PCM, 显式降位并指定 pcm_s16le
        audio = (AudioSegment.from_file(tmp).set_channels(1)
                 .set_frame_rate(16000).set_sample_width(2))
        audio.export(tmp, format="wav", codec="pcm_s16le")
        t_conv = time.perf_counter() - t_conv0

        avg_db = round(audio.dBFS, 1) if audio.dBFS is not None else None
        peak_db = round(audio.max_dBFS, 1)
        print(f"[录音] 角色={role_id} 时长={len(audio) / 1000:.2f}s "
              f"平均={avg_db}dBFS 峰值={peak_db}dBFS")

        vad_thr = float(os.getenv('VAD_THRESHOLD_DBFS', '-45'))
        if not has_speech_signal(audio, vad_thr):
            print(f"[VAD] 峰值 {peak_db} dBFS 低于阈值 {vad_thr}")
            emit('ai_response', {'text': '未检测到有效语音（录音音量偏低）：请靠近麦克风、'
                                         '稍大声完整说一句再停止录音',
                                 'audio_base64': None, 'role': role_id})
            return

        t_asr0 = time.perf_counter()
        user_text = recognize_speech(tmp)
        t_asr = time.perf_counter() - t_asr0
        print(f"语音识别结果: {user_text}")

        if len(user_text.strip()) < 2:
            print(f"[ASR] 结果过短({user_text!r}), 视为未听清")
            try:
                dbg = os.path.join('..', 'results', 'asr_debug')
                os.makedirs(dbg, exist_ok=True)
                dst = os.path.join(dbg, time.strftime('%H%M%S') + '_persona_raw.wav')
                with open(tmp, 'rb') as s, open(dst, 'wb') as d:
                    d.write(s.read())
                print(f"[ASR] 原始录音已保存: {dst}")
            except Exception as e:
                print(f"[ASR] 保存原始录音失败: {e}")
            emit('ai_response', {'text': f'没听清（只识别到“{user_text}”），'
                                         '请靠近麦克风、完整说一句再试',
                                 'audio_base64': None, 'role': role_id,
                                 'recognized_text': user_text})
            return

        result = reply(user_text, role_id, data.get('tts_engine'))
        result['recognized_text'] = user_text
        result['timings'].update({
            'convert_ms': round(t_conv * 1000, 1),
            'asr_ms': round(t_asr * 1000, 1),
            'e2e_ms': round((time.perf_counter() - t_start) * 1000, 1)})
        emit('ai_response', result)
    except sr.UnknownValueError:
        emit('ai_response', {'text': '未能识别语音，请重试',
                             'audio_base64': None, 'role': role_id})
    except sr.RequestError as e:
        emit('ai_response', {'text': f'语音识别服务异常：{e}',
                             'audio_base64': None, 'role': role_id})
    except Exception as e:
        emit('ai_response', {'text': f'语音处理失败：{e}',
                             'audio_base64': None, 'role': role_id})
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


@socketio.on('preview_voice')
def handle_preview(data):
    """试听当前角色音色（不调用大模型，不写入历史）。"""
    role_id = normalize_role(data.get('role'))
    role = get_role(role_id)
    text = f"你好，我是{role['name']}，很高兴和你聊天。今天想聊点什么呢？"
    (voice, rate, pitch, volume,
     sapi_keyword, emotion) = build_voice_params(role_id, text)
    engine = (data.get('tts_engine') or tts_service.name).strip().lower()
    if engine not in ('sapi', 'edge'):
        engine = tts_service.name
    t0 = time.perf_counter()
    audio_b64, mime = tts_service.generate_audio(
        text, voice, rate, pitch, volume, sapi_keyword, engine=engine)
    t_tts = round((time.perf_counter() - t0) * 1000, 1)
    print(f"[试听] 角色={role_id} 引擎={engine} rate={rate} pitch={pitch} TTS={t_tts}ms")
    emit('preview_audio', {'audio_base64': audio_b64,
                           'mime': mime, 'role': role_id, 'tts_engine': engine,
                           'voice_params': {'rate': rate, 'pitch': pitch},
                           'text': text, 'timings': {'tts_ms': t_tts}})


if __name__ == '__main__':
    host = os.getenv('FLASK_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_PORT', '5002'))
    print(f"启动服务: http://{host}:{port}")
    socketio.run(app, host=host, port=port,
                 debug=False, use_reloader=False,
                 allow_unsafe_werkzeug=True)
