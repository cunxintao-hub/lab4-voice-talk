# -*- coding: utf-8 -*-
"""端到端冒烟测试: 不依赖浏览器, 直接以 Socket.IO 客户端验证后端链路。

用法:
    python tests/smoke_test.py                    # 文本对话(默认)
    python tests/smoke_test.py --voice xxx.wav    # 语音链路(需 ffmpeg)
产物:
    tests/out/reply.wav                            # 后端返回的 TTS 音频
"""
import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

import requests
import socketio

BASE = os.getenv('SERVER', 'http://127.0.0.1:5000')
OUT = Path(__file__).resolve().parent / 'out'
OUT.mkdir(exist_ok=True)


def check_health():
    r = requests.get(f'{BASE}/health', timeout=10)
    print('[health]', r.status_code, r.text)
    return r.json()


def run_text(question: str, timeout: float = 120):
    sio = socketio.Client()
    result = {}

    @sio.on('ai_response')
    def on_ai(data):
        result.update(data)
        sio.disconnect()

    sio.connect(BASE, transports=['websocket'])
    t0 = time.time()
    sio.emit('text_message', {'text': question})
    while not result and time.time() - t0 < timeout:
        sio.sleep(0.1)
    elapsed = time.time() - t0
    sio.disconnect()

    print(f'[问] {question}')
    print(f'[答] {result.get("text")}')
    print(f'[耗时] {elapsed:.2f}s   [音频] {len(result.get("audio_base64") or "")} base64 字符')

    if result.get('audio_base64'):
        audio = base64.b64decode(result['audio_base64'])
        (OUT / 'reply.wav').write_bytes(audio)
        print(f'[音频已保存] {OUT / "reply.wav"} ({len(audio)} 字节)')
    else:
        print('[警告] 未返回音频, 检查 TTS_ENGINE 或系统语音包')
    return result


def run_voice(wav_path: str, timeout: float = 180):
    sio = socketio.Client()
    result = {}

    @sio.on('ai_response')
    def on_ai(data):
        result.update(data)
        sio.disconnect()

    sio.connect(BASE, transports=['websocket'])
    payload = base64.b64encode(Path(wav_path).read_bytes()).decode()
    t0 = time.time()
    sio.emit('voice_message', {'voice_base64': payload})
    while not result and time.time() - t0 < timeout:
        sio.sleep(0.1)
    elapsed = time.time() - t0
    sio.disconnect()

    print(f'[识别] {result.get("recognized_text")}')
    print(f'[答] {result.get("text")}')
    print(f'[耗时] {elapsed:.2f}s')
    return result


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--text', default='请用一句话介绍你自己')
    ap.add_argument('--voice', help='待识别的 wav 路径(16kHz 单声道)')
    args = ap.parse_args()

    h = check_health()
    if h.get('llama_server') != 'ok':
        print('[中止] llama-server 不可达, 请先启动 llama-server (8080)')
        sys.exit(1)

    if args.voice:
        run_voice(args.voice)
    else:
        run_text(args.text)