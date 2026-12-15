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

    // 发送到后端
    socket.emit('text_message', { text });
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
            socket.emit('voice_message', { voice_base64: base64 });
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
function addUserMessage(text) {
    const messageEl = document.createElement('div');
    messageEl.className = 'message user-message';
    messageEl.innerHTML = `<p>${text}</p>`;
    chatContainer.appendChild(messageEl);
    scrollToBottom();
    return messageEl;
}

// 添加 AI 消息
function addAIMessage(text) {
    const messageEl = document.createElement('div');
    messageEl.className = 'message ai-message';
    messageEl.innerHTML = `<p>${text}</p>`;
    chatContainer.appendChild(messageEl);
    scrollToBottom();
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

// ------------------------- 兼容性处理 -------------------------
// 检查浏览器支持
document.addEventListener('DOMContentLoaded', () => {
    if (!window.MediaRecorder) {
        addSystemMessage('提示: 您的浏览器不支持 MediaRecorder API, 语音功能可能无法使用');
    }
    if (!window.SpeechRecognition && !window.webkitSpeechRecognition) {
        // 说明: 本项目语音识别在后端完成, 此处提示仅用于兼容性说明
        console.log('浏览器未提供 Web Speech API, 识别由后端 Vosk/Google 完成');
    }
});