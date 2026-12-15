// 初始化 WebSocket 连接
const socket = io();

// DOM 元素获取
const chatContainer = document.getElementById('chatContainer');
const textInput = document.getElementById('textInput');
const sendBtn = document.getElementById('sendBtn');
const voiceBtn = document.getElementById('voiceBtn');
const voiceStatus = document.getElementById('voiceStatus');
const connectionStatus = document.getElementById('connectionStatus');
const statusDot = connectionStatus.querySelector('.status-dot');

// 全局状态变量
let isRecording = false;
let mediaRecorder = null;
let audioChunks = [];
let lastVoiceEl = null;   // 最近一条语音输入气泡, 用于回填识别结果

// TTS 调节与聊天记录(保存在本机 localStorage)
const RATE_KEY = 'tts_rate';
const VOLUME_KEY = 'tts_volume';
const CHAT_KEY = 'chat_history';

const rateSlider = document.getElementById('rateSlider');
const volumeSlider = document.getElementById('volumeSlider');
const rateValue = document.getElementById('rateValue');
const volumeValue = document.getElementById('volumeValue');
const clearChatBtn = document.getElementById('clearChatBtn');
const engineSelect = document.getElementById('engineSelect');

let ttsRate = parseInt(localStorage.getItem(RATE_KEY) || '0', 10);
let ttsVolume = parseInt(localStorage.getItem(VOLUME_KEY) || '100', 10);
let ttsEngine = localStorage.getItem('tts_engine') || 'edge';

// ------------------------- WebSocket 事件处理 -------------------------
// 连接成功
socket.on('connection_status', (data) => {
    if (data.status === 'connected') {
        statusDot.className = 'status-dot online';
        connectionStatus.innerHTML = `<span class="status-dot online"></span> 已连接`;
        addSystemMessage('已成功连接到服务器, 可以开始对话!');
    }
});

// 接收 AI 响应
socket.on('ai_response', (data) => {
    const { text, audio_base64, recognized_text } = data;

    // 添加 AI 文本消息
    addAIMessage(text);

    // 如果有语音数据, 自动播放
    if (audio_base64) {
        playAudio(audio_base64);
    }

    // 如果有语音识别结果, 回填到对应的语音输入气泡
    if (recognized_text && lastVoiceEl) {
        const recognizedEl = document.createElement('div');
        recognizedEl.className = 'recognized-text';
        recognizedEl.textContent = `识别结果: ${recognized_text}`;
        lastVoiceEl.appendChild(recognizedEl);
        lastVoiceEl = null;
    }
});

// 连接错误
socket.onerror = (error) => {
    statusDot.className = 'status-dot offline';
    connectionStatus.innerHTML = `<span class="status-dot offline"></span> 连接错误`;
    addSystemMessage(`连接错误: ${error.message || '未知错误'}`);
};

// 连接断开
socket.on('disconnect', () => {
    statusDot.className = 'status-dot offline';
    connectionStatus.innerHTML = `<span class="status-dot offline"></span> 已断开`;
    addSystemMessage('与服务器的连接已断开, 请刷新页面重试');
});

// ------------------------- 文本消息处理 -------------------------
// 发送按钮点击事件
sendBtn.addEventListener('click', sendTextMessage);

// 文本框回车事件
textInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') {
        sendTextMessage();
    }
});

// 发送文本消息
function sendTextMessage() {
    const text = textInput.value.trim();
    if (!text) return;

    // 添加用户消息到界面
    addUserMessage(text);

    // 清空输入框
    textInput.value = '';

    // 发送到后端(附带引擎/语速/音量, 由后端 TTS 使用)
    socket.emit('text_message', {
        text,
        rate: ttsRate,
        volume: ttsVolume,
        tts_engine: ttsEngine
    });
}

// ------------------------- 语音消息处理 -------------------------
// 语音按钮点击事件
voiceBtn.addEventListener('click', toggleRecording);

// 切换录音状态
function toggleRecording() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        addSystemMessage('浏览器不支持语音录制功能, 请使用 Chrome 浏览器');
        return;
    }

    if (isRecording) {
        stopRecording();   // 停止录音
    } else {
        startRecording();  // 开始录音
    }
}

// 开始录音
async function startRecording() {
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        mediaRecorder = new MediaRecorder(stream);
        audioChunks = [];

        // 收集音频数据
        mediaRecorder.ondataavailable = (e) => {
            audioChunks.push(e.data);
        };

        // 录音结束回调
        mediaRecorder.onstop = () => {
            stream.getTracks().forEach(track => track.stop());
        };

        // 启动录音
        mediaRecorder.start();
        isRecording = true;
        voiceBtn.classList.add('recording');
        voiceStatus.textContent = '正在录音... (点击停止)';
        addSystemMessage('开始录音, 请说话...');
        // 先插入一条语音输入气泡, 识别结果稍后回填
        lastVoiceEl = addUserMessage('🎤 语音输入');
    } catch (error) {
        if (error.name === 'NotAllowedError') {
            addSystemMessage('麦克风权限被拒绝, 请在浏览器设置中允许麦克风访问');
        } else {
            addSystemMessage(`录音启动失败: ${error.message}`);
        }
    }
}

// 停止录音
function stopRecording() {
    if (!mediaRecorder) return;

    // 停止录音
    mediaRecorder.stop();
    isRecording = false;
    voiceBtn.classList.remove('recording');
    voiceStatus.textContent = '录音已停止, 正在识别...';

    // 处理录音数据
    mediaRecorder.onstop = () => {
        const audioBlob = new Blob(audioChunks, { type: 'audio/wav' });

        // 转换为 base64
        const reader = new FileReader();
        reader.onload = (e) => {
            const base64 = e.target.result.split(',')[1]; // 去除 data URL 前缀
            socket.emit('voice_message', {
                voice_base64: base64,
                rate: ttsRate,
                volume: ttsVolume,
                tts_engine: ttsEngine
            });
        };
        reader.readAsDataURL(audioBlob);

        // 释放麦克风
        if (mediaRecorder.stream) {
            mediaRecorder.stream.getTracks().forEach(track => track.stop());
        }
        voiceStatus.textContent = '点击开始录音';
    };
}

// ------------------------- 界面更新函数 -------------------------
// 添加系统消息
function addSystemMessage(text) {
    const messageEl = document.createElement('div');
    messageEl.className = 'message system-message';
    messageEl.innerHTML = `<p>${text}</p>`;
    chatContainer.appendChild(messageEl);
    scrollToBottom();
}

// 添加用户消息
function addUserMessage(text, persist = true) {
    const messageEl = document.createElement('div');
    messageEl.className = 'message user-message';
    messageEl.innerHTML = `<p>${text}</p>`;
    chatContainer.appendChild(messageEl);
    scrollToBottom();
    if (persist) persistMessage('user', text);
    return messageEl;
}

// 添加 AI 消息
function addAIMessage(text, persist = true) {
    const messageEl = document.createElement('div');
    messageEl.className = 'message ai-message';
    messageEl.innerHTML = `<p>${text}</p>`;
    chatContainer.appendChild(messageEl);
    scrollToBottom();
    if (persist) persistMessage('ai', text);
}

// 滚动到聊天底部
function scrollToBottom() {
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

// ------------------------- 音频播放函数 -------------------------
// 播放 base64 编码的音频
function playAudio(audioBase64) {
    try {
        // 创建音频 URL
        const audioUrl = `data:audio/wav;base64,${audioBase64}`;
        const audio = new Audio(audioUrl);

        // 播放音频
        audio.play().catch((error) => {
            addSystemMessage(`音频播放失败: ${error.message} (可能需要手动点击播放)`);

            // 提供手动播放选项
            const lastAIMessage = chatContainer.lastElementChild;
            const playBtn = document.createElement('button');
            playBtn.className = 'btn play-btn';
            playBtn.style.marginTop = '8px';
            playBtn.style.padding = '4px 8px';
            playBtn.style.fontSize = '0.8rem';
            playBtn.innerHTML = '<i class="fas fa-play"></i> 手动播放';
            playBtn.addEventListener('click', () => audio.play());
            lastAIMessage.appendChild(playBtn);
        });
    } catch (error) {
        addSystemMessage(`音频处理失败: ${error.message}`);
    }
}

// ------------------------- TTS 调节与聊天记录 -------------------------
// 保存一条消息(最多 50 条), 刷新页面后自动恢复
function persistMessage(type, text) {
    const history = JSON.parse(localStorage.getItem(CHAT_KEY) || '[]');
    history.push({ type, text, time: new Date().toISOString() });
    localStorage.setItem(CHAT_KEY, JSON.stringify(history.slice(-50)));
}

// 页面加载时恢复聊天记录(恢复时不再重复写入 localStorage)
function restoreChatHistory() {
    const history = JSON.parse(localStorage.getItem(CHAT_KEY) || '[]');
    history.forEach(m => {
        if (m.type === 'user') addUserMessage(m.text, false);
        else addAIMessage(m.text, false);
    });
    if (history.length) {
        addSystemMessage(`已恢复本机保存的 ${history.length} 条聊天记录`);
    }
}

function formatRate(v) {
    return v > 0 ? `+${v}` : `${v}`;
}

// 语速(-10~10) / 音量(0~100) / 音色引擎: 即时保存, 随消息发送
function initTtsControls() {
    engineSelect.value = ttsEngine;
    rateSlider.value = ttsRate;
    rateValue.textContent = formatRate(ttsRate);
    volumeSlider.value = ttsVolume;
    volumeValue.textContent = ttsVolume;

    engineSelect.addEventListener('change', () => {
        ttsEngine = engineSelect.value;
        localStorage.setItem('tts_engine', ttsEngine);
        addSystemMessage(ttsEngine === 'edge'
            ? '已切换到在线 edge 音色（更自然，每句多约 2 秒）'
            : '已切换到本地 SAPI 音色（快、离线，机械感较强）');
    });
    rateSlider.addEventListener('input', () => {
        ttsRate = parseInt(rateSlider.value, 10);
        rateValue.textContent = formatRate(ttsRate);
        localStorage.setItem(RATE_KEY, ttsRate);
    });
    volumeSlider.addEventListener('input', () => {
        ttsVolume = parseInt(volumeSlider.value, 10);
        volumeValue.textContent = ttsVolume;
        localStorage.setItem(VOLUME_KEY, ttsVolume);
    });
    clearChatBtn.addEventListener('click', () => {
        localStorage.removeItem(CHAT_KEY);
        chatContainer.querySelectorAll('.user-message, .ai-message')
            .forEach(el => el.remove());
        addSystemMessage('已清空本机保存的聊天记录');
    });
}

// ------------------------- 兼容性处理 -------------------------
// 检查浏览器支持
document.addEventListener('DOMContentLoaded', () => {
    initTtsControls();
    restoreChatHistory();
    if (!window.MediaRecorder) {
        addSystemMessage('提示: 您的浏览器不支持 MediaRecorder API, 语音功能可能无法使用');
    }
    if (!window.SpeechRecognition && !window.webkitSpeechRecognition) {
        // 说明: 本项目语音识别在后端完成, 此处提示仅用于兼容性说明
        console.log('浏览器未提供 Web Speech API, 识别由后端 Vosk/Google 完成');
    }
});