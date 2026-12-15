// ============ 多角色语音人格助手（Extend Lab 4）============
const socket = io();

const chatContainer = document.getElementById('chatContainer');
const textInput = document.getElementById('textInput');
const sendBtn = document.getElementById('sendBtn');
const voiceBtn = document.getElementById('voiceBtn');
const voiceStatus = document.getElementById('voiceStatus');
const previewBtn = document.getElementById('previewBtn');
const roleBar = document.getElementById('roleBar');
const connectionStatus = document.getElementById('connectionStatus');
const statusDot = connectionStatus.querySelector('.status-dot');

const EMOTION_LABEL = {
    neutral: '平静', happy: '开心', sad: '低落',
    angry: '不满', surprised: '惊讶'
};

let isRecording = false;
let mediaRecorder = null;
let audioChunks = [];
let lastVoiceEl = null;   // 最近一条语音输入气泡, 用于回填识别结果
let selectedRole = localStorage.getItem('personaRole') || window.DEFAULT_ROLE;
if (!window.ROLES[selectedRole]) selectedRole = window.DEFAULT_ROLE;

// ---------- 角色选择 ----------
function applyRole(id, announce) {
    selectedRole = id;
    localStorage.setItem('personaRole', id);
    document.body.style.setProperty('--theme', window.ROLES[id].theme);
    document.querySelectorAll('.role-chip').forEach(el =>
        el.classList.toggle('active', el.dataset.role === id));
    if (announce) {
        const role = window.ROLES[id];
        addSystemMessage(
            `已切换角色：${role.avatar} ${role.name}（${role.desc}）`);
    }
}

function renderRoleBar() {
    roleBar.innerHTML = '';
    Object.entries(window.ROLES).forEach(([id, role]) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'role-chip' + (id === selectedRole ? ' active' : '');
        btn.dataset.role = id;

        const avatar = document.createElement('span');
        avatar.className = 'role-avatar';
        avatar.textContent = role.avatar;

        const name = document.createElement('span');
        name.className = 'role-name';
        name.textContent = role.name;

        const desc = document.createElement('span');
        desc.className = 'role-desc';
        desc.textContent = role.desc;

        btn.append(avatar, name, desc);
        btn.addEventListener('click', () => applyRole(id, true));
        roleBar.appendChild(btn);
    });
}

// ---------- WebSocket ----------
socket.on('connection_status', (data) => {
    if (data.status === 'connected') {
        statusDot.className = 'status-dot online';
        connectionStatus.innerHTML =
            '<span class="status-dot online"></span> 已连接';
        addSystemMessage('已连接到服务器，可以开始对话！');
    }
});

socket.on('ai_response', (data) => {
    if (data.text) addAIMessage(data.text, data.role_name, data.emotion, data.timings);
    if (data.audio_base64) playAudio(data.audio_base64, data.mime);
    if (data.recognized_text && lastVoiceEl) {
        const el = document.createElement('div');
        el.className = 'recognized-text';
        el.textContent = `识别结果：${data.recognized_text}`;
        lastVoiceEl.appendChild(el);
        lastVoiceEl = null;
    }
});

socket.on('preview_audio', (data) => {
    if (data.audio_base64) {
        playAudio(data.audio_base64, data.mime);
        const t = data.timings ? `（${data.tts_engine || ''} TTS ${data.timings.tts_ms} ms）` : '';
        const p = data.voice_params ? ` rate=${data.voice_params.rate}, pitch=${data.voice_params.pitch}Hz` : '';
        addSystemMessage(`试听：${data.text}${p}${t}`);
        return;
    }
    // edge 依赖外网: 失败时回退本地 SAPI, 只回退一次避免循环
    if (data.tts_engine && data.tts_engine !== 'sapi') {
        addSystemMessage('edge 在线音色不可用（检查网络），已回退本地 SAPI 重试');
        socket.emit('preview_voice', { role: data.role || selectedRole, tts_engine: 'sapi' });
    } else {
        addSystemMessage('试听失败：本地 SAPI 合成没有返回音频');
    }
});

socket.on('disconnect', () => {
    statusDot.className = 'status-dot offline';
    connectionStatus.innerHTML =
        '<span class="status-dot offline"></span> 已断开';
    addSystemMessage('与服务器的连接已断开，请刷新页面重试');
});

// ---------- 文本消息 ----------
sendBtn.addEventListener('click', sendTextMessage);
textInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') sendTextMessage();
});

function sendTextMessage() {
    const text = textInput.value.trim();
    if (!text) return;
    addUserMessage(text);
    textInput.value = '';
    socket.emit('text_message', { text, role: selectedRole });
}

// ---------- 语音消息 ----------
voiceBtn.addEventListener('click', toggleRecording);
previewBtn.addEventListener('click', () => {
    // 试听固定用 edge 在线神经音色: SAPI 没有音高属性, 只有 edge 能听出 pitch 差异
    addSystemMessage(`正在用 edge 神经音色试听「${window.ROLES[selectedRole].name}」…`);
    socket.emit('preview_voice', { role: selectedRole, tts_engine: 'edge' });
});

function toggleRecording() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        addSystemMessage('浏览器不支持语音录制功能，请使用 Chrome 浏览器');
        return;
    }
    if (isRecording) stopRecording();
    else startRecording();
}

async function startRecording() {
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        mediaRecorder = new MediaRecorder(stream);
        audioChunks = [];
        mediaRecorder.ondataavailable = (e) => audioChunks.push(e.data);
        mediaRecorder.start();
        isRecording = true;
        voiceBtn.classList.add('recording');
        voiceStatus.textContent = '正在录音...（点击停止）';
        addSystemMessage(
            `开始录音，当前角色：${window.ROLES[selectedRole].name}`);
        lastVoiceEl = addUserMessage('🎤 语音输入');
    } catch (error) {
        if (error.name === 'NotAllowedError') {
            addSystemMessage('麦克风权限被拒绝，请在浏览器设置中允许麦克风访问');
        } else {
            addSystemMessage(`录音启动失败：${error.message}`);
        }
    }
}

function stopRecording() {
    if (!mediaRecorder) return;
    mediaRecorder.stop();
    isRecording = false;
    voiceBtn.classList.remove('recording');
    voiceStatus.textContent = '录音已停止，正在识别...';

    mediaRecorder.onstop = () => {
        const audioBlob = new Blob(audioChunks, { type: 'audio/wav' });
        const reader = new FileReader();
        reader.onload = (e) => {
            const base64 = e.target.result.split(',')[1];
            voiceStatus.textContent = '点击开始录音';
            socket.emit('voice_message', {
                voice_base64: base64,
                role: selectedRole
            });
        };
        reader.readAsDataURL(audioBlob);
    };
}

// ---------- 界面更新 ----------
function addSystemMessage(text) {
    const el = document.createElement('div');
    el.className = 'message system-message';
    const p = document.createElement('p');
    p.textContent = text;
    el.appendChild(p);
    chatContainer.appendChild(el);
    scrollToBottom();
}

function addUserMessage(text) {
    const el = document.createElement('div');
    el.className = 'message user-message';
    const p = document.createElement('p');
    p.textContent = text;
    el.appendChild(p);
    chatContainer.appendChild(el);
    scrollToBottom();
    return el;
}

function addAIMessage(text, roleName, emotion, timings) {
    const el = document.createElement('div');
    el.className = 'message ai-message';
    const meta = document.createElement('div');
    meta.className = 'ai-meta';
    const label = EMOTION_LABEL[emotion] || '平静';
    let suffix = '';
    if (timings && timings.total_ms) {
        suffix = ` · ${timings.total_ms} ms`;
        if (timings.asr_ms) suffix += `（ASR ${timings.asr_ms} / TTS ${timings.tts_ms}）`;
    }
    meta.textContent = `${roleName || 'AI'} · ${label}${suffix}`;
    const p = document.createElement('p');
    p.textContent = text;
    el.append(meta, p);
    chatContainer.appendChild(el);
    scrollToBottom();
}

function scrollToBottom() {
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

function playAudio(audioBase64, mime) {
    try {
        const url = `data:${mime || 'audio/wav'};base64,${audioBase64}`;
        const audio = new Audio(url);
        audio.play().catch((error) => {
            addSystemMessage(
                `音频播放失败：${error.message}（请先点击页面再试听）`);
        });
    } catch (error) {
        addSystemMessage(`音频处理失败：${error.message}`);
    }
}

// ---------- 初始化 ----------
document.addEventListener('DOMContentLoaded', () => {
    renderRoleBar();
    applyRole(selectedRole, false);
    if (!window.MediaRecorder) {
        addSystemMessage('提示：您的浏览器不支持 MediaRecorder API，语音功能可能不可用');
    }
});
