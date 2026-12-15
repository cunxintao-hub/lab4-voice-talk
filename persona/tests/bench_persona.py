# -*- coding: utf-8 -*-
"""Extend Lab 4 评测脚本: 角色一致性 / 上下文隔离 / 时延对比 / 音色样本导出。

用法:
    python tests/bench_persona.py --mode consistency   # 角色一致性与上下文隔离(文本链路)
    python tests/bench_persona.py --mode latency --rounds 3   # SAPI/edge × 角色的语音链路时延
    python tests/bench_persona.py --mode samples       # 导出各角色试听音频(供 MOS 人工评分)
产物:
    results/persona_consistency.json / persona_latency.json / audio_samples/*.wav|mp3
"""
import argparse
import base64
import json
import statistics
import sys
import time
from pathlib import Path

import requests
import socketio

BASE = 'http://127.0.0.1:5002'
ROOT = Path(__file__).resolve().parent.parent.parent   # lab4-voice-talk 根目录
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 便于 import roles
OUT = ROOT / 'results'
OUT.mkdir(exist_ok=True)

# 表3 角色一致性测试用例(角色 -> 测试问题)
CASES = [
    ('sweet_girl', '我今天好累'),
    ('calm_mentor', '什么是 WebSocket？'),
    ('kid', '为什么天空是蓝色的？'),
    ('storyteller', '给我讲讲人工智能'),
]


def ask(event, payload, reply_event='ai_response', timeout=180):
    sio = socketio.Client()
    res = {}

    @sio.on(reply_event)
    def on_reply(data):
        res.update(data)
        sio.disconnect()

    sio.connect(BASE, transports=['websocket'])
    t0 = time.perf_counter()
    sio.emit(event, payload)
    while not res and time.perf_counter() - t0 < timeout:
        sio.sleep(0.05)
    wall = time.perf_counter() - t0
    sio.disconnect()
    return res, wall


def mode_consistency():
    rows = []
    for role, q in CASES:
        data, wall = ask('text_message', {'text': q, 'role': role})
        row = {'role': role, 'role_name': data.get('role_name'), 'q': q,
               'answer': data.get('text'), 'emotion': data.get('emotion'),
               'voice_params': data.get('voice_params'),
               'timings': data.get('timings'), 'wall_s': round(wall, 2),
               'answer_len': len(data.get('text') or '')}
        rows.append(row)
        print(f"[{role}] {q}\n  -> {row['answer']}\n  情绪={row['emotion']} "
              f"韵律={row['voice_params']} 字数={row['answer_len']}")

    # 上下文隔离: 先告诉小甜名字, 再问老陈
    d1, _ = ask('text_message', {'text': '我叫小林，记住我的名字', 'role': 'sweet_girl'})
    print(f"[隔离·小甜] 我叫小林 -> {d1.get('text')}")
    d2, _ = ask('text_message', {'text': '我叫什么名字？', 'role': 'calm_mentor'})
    print(f"[隔离·老陈] 我叫什么名字？ -> {d2.get('text')}")
    d3, _ = ask('text_message', {'text': '我刚才告诉你我叫什么？', 'role': 'sweet_girl'})
    print(f"[隔离·小甜复问] -> {d3.get('text')}")

    # 非法角色兜底
    d4, _ = ask('text_message', {'text': '你好', 'role': 'not_exist_role'})
    print(f"[非法角色] role=not_exist_role -> 角色={d4.get('role')} 文本={d4.get('text')}")

    report = {'cases': rows,
              'isolation': {
                  'sweet_girl_remember': d1.get('text'),
                  'calm_mentor_ask': d2.get('text'),
                  'sweet_girl_recall': d3.get('text'),
                  'mentor_leaked': '小林' in (d2.get('text') or ''),
              },
              'invalid_role_fallback': {'role': d4.get('role'), 'text': d4.get('text')}}
    path = OUT / 'persona_consistency.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('[已保存]', path)


def mode_latency(rounds=3):
    configs = [('sapi', 'sweet_girl'), ('sapi', 'calm_mentor'),
               ('edge', 'sweet_girl'), ('edge', 'storyteller')]
    fixtures = ['q1_selfintro', 'q2_weather', 'q3_role']
    report = {'rounds': rounds, 'configs': []}
    for engine, role in configs:
        rows = []
        for i in range(rounds):
            for name in fixtures:
                wav = (OUT / 'fixtures' / f'{name}.wav').read_bytes()
                data, wall = ask('voice_message', {
                    'voice_base64': base64.b64encode(wav).decode(),
                    'role': role, 'tts_engine': engine})
                t = data.get('timings') or {}
                rows.append({'engine': engine, 'role': role, 'wav': name,
                             'recognized': data.get('recognized_text'),
                             'text': data.get('text'),
                             'emotion': data.get('emotion'),
                             'timings': t, 'wall_s': round(wall, 2)})
                print(f"[{engine}·{role}] {name} 识别={data.get('recognized_text')} "
                      f"ASR={t.get('asr_ms')} LLM={t.get('llm_ms')} "
                      f"TTS={t.get('tts_ms')} E2E={t.get('e2e_ms')}ms")
        def mean(key):
            vals = [r['timings'][key] for r in rows if key in (r['timings'] or {})]
            return round(statistics.mean(vals), 1) if vals else None
        summary = {'engine': engine, 'role': role,
                   'asr_ms': mean('asr_ms'), 'llm_ms': mean('llm_ms'),
                   'tts_ms': mean('tts_ms'), 'e2e_ms': mean('e2e_ms'),
                   'wall_ms': round(statistics.mean([r['wall_s'] * 1000 for r in rows]), 1),
                   'emotion': rows[-1]['emotion'] if rows else None, 'rows': rows}
        report['configs'].append(summary)
        print(f"[汇总] {engine}·{role} ASR={summary['asr_ms']} LLM={summary['llm_ms']} "
              f"TTS={summary['tts_ms']} E2E={summary['e2e_ms']}")
    path = OUT / 'persona_latency.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('[已保存]', path)


def mode_samples():
    """导出各角色试听音频, 供人工 MOS 评分(文件名含角色与引擎)。"""
    from roles import ROLES
    out_dir = OUT / 'audio_samples'
    out_dir.mkdir(exist_ok=True)
    index = []
    for role in ROLES:
        for engine in ('sapi', 'edge'):
            data, wall = ask('preview_voice', {'role': role, 'tts_engine': engine},
                             reply_event='preview_audio')
            b64 = data.get('audio_base64')
            if not b64:
                print(f"[跳过] {role}-{engine} 未返回音频")
                continue
            ext = 'mp3' if data.get('mime') == 'audio/mp3' else 'wav'
            path = out_dir / f"{role}_{engine}.{ext}"
            path.write_bytes(base64.b64decode(b64))
            index.append({'role': role, 'engine': engine, 'file': path.name,
                          'tts_ms': (data.get('timings') or {}).get('tts_ms'),
                          'text': data.get('text')})
            print(f"[样本] {path.name} TTS={(data.get('timings') or {}).get('tts_ms')}ms")
    (OUT / 'audio_samples' / 'index.json').write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', default='consistency',
                    choices=['consistency', 'latency', 'samples'])
    ap.add_argument('--rounds', type=int, default=3)
    args = ap.parse_args()
    print('[health]', requests.get(f'{BASE}/health', timeout=10).json())
    if args.mode == 'consistency':
        mode_consistency()
    elif args.mode == 'latency':
        mode_latency(args.rounds)
    else:
        mode_samples()
