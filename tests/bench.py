# -*- coding: utf-8 -*-
"""时延基准测试: 通过 Socket.IO 走完整链路, 采集各阶段耗时并落盘 JSON。

用法:
    python tests/bench.py --rounds 3 --out results/bench_core.json
说明:
    服务端在 ai_response 中回传 timings(convert/asr/llm/tts/total), 本脚本只做透传与统计,
    端到端耗时同时用客户端墙钟时间测量(含 WebSocket 传输)。
"""
import argparse
import base64
import json
import statistics
import time
from pathlib import Path

import requests
import socketio

BASE = 'http://127.0.0.1:5000'
ROOT = Path(__file__).resolve().parent.parent


def ask(payload_event, payload, timeout=180):
    """发送一次事件并等待 ai_response, 返回 (响应数据, 客户端墙钟秒数)。"""
    sio = socketio.Client()
    result = {}

    @sio.on('ai_response')
    def on_ai(data):
        result.update(data)
        sio.disconnect()

    sio.connect(BASE, transports=['websocket'])
    t0 = time.perf_counter()
    sio.emit(payload_event, payload)
    while not result and time.perf_counter() - t0 < timeout:
        sio.sleep(0.05)
    wall = time.perf_counter() - t0
    sio.disconnect()
    return result, wall


def summarize(rows, keys):
    out = {}
    for k in keys:
        vals = [r['timings'][k] for r in rows if r.get('timings') and k in r['timings']]
        if vals:
            out[k] = {'mean': round(statistics.mean(vals), 1),
                      'min': round(min(vals), 1),
                      'max': round(max(vals), 1),
                      'n': len(vals)}
    wall = [r['wall_s'] * 1000 for r in rows]
    out['wall_ms'] = {'mean': round(statistics.mean(wall), 1),
                      'min': round(min(wall), 1),
                      'max': round(max(wall), 1),
                      'n': len(wall)}
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--rounds', type=int, default=3)
    ap.add_argument('--out', default=str(ROOT / 'results' / 'bench_core.json'))
    ap.add_argument('--role', default=None, help='角色 id(仅 persona 项目使用)')
    args = ap.parse_args()

    health = requests.get(f'{BASE}/health', timeout=10).json()
    print('[health]', health)

    text_qs = ['你好', '请用一句话介绍你自己', '什么是 WebSocket?']
    voice_qs = ['q1_selfintro', 'q2_weather', 'q3_role']

    text_rows, voice_rows = [], []
    for i in range(args.rounds):
        for q in text_qs:
            data, wall = ask('text_message', {'text': q})
            text_rows.append({'q': q, 'text': data.get('text'),
                              'timings': data.get('timings'), 'wall_s': wall})
            print(f'[文本 {i+1}] {q} -> {data.get("timings")} wall={wall:.2f}s')

        for name in voice_qs:
            wav = (ROOT / 'results' / 'fixtures' / f'{name}.wav').read_bytes()
            payload = {'voice_base64': base64.b64encode(wav).decode()}
            data, wall = ask('voice_message', payload)
            voice_rows.append({'wav': name, 'recognized': data.get('recognized_text'),
                               'text': data.get('text'),
                               'timings': data.get('timings'), 'wall_s': wall})
            print(f'[语音 {i+1}] {name} 识别={data.get("recognized_text")} '
                  f'-> {data.get("timings")} wall={wall:.2f}s')

    report = {
        'health': health,
        'rounds': args.rounds,
        'text': {'rows': text_rows,
                 'summary': summarize(text_rows, ['llm_ms', 'tts_ms', 'total_ms'])},
        'voice': {'rows': voice_rows,
                  'summary': summarize(voice_rows,
                                       ['convert_ms', 'asr_ms', 'llm_ms', 'tts_ms', 'total_ms'])},
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('[已保存]', out)
    print('[文本汇总]', json.dumps(report['text']['summary'], ensure_ascii=False))
    print('[语音汇总]', json.dumps(report['voice']['summary'], ensure_ascii=False))
