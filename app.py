import streamlit as st
import streamlit.components.v1 as components
from openai import OpenAI
from collections import Counter
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
import pandas as pd
import tempfile
import inspect
import base64
import struct
import wave
import math
import os
import re
import io
import random

# 💡 한국 표준시(KST, UTC+9) 설정
KST = timezone(timedelta(hours=9))

def get_kst_now():
    return datetime.now(KST)

# 💡 깃허브 유출 방지: Secrets에서 키를 가져오며 앞뒤 공백/줄바꿈 자동 제거
API_KEY = st.secrets["OPENAI_API_KEY"].strip()
client = OpenAI(api_key=API_KEY)

st.set_page_config(page_title="맞춤형 기초학력 지원 앱", layout="wide")

# ==========================================
# 0. 커스텀 녹음기 (1초 지연 빨간불 점등 + 실시간 음파 파형)
# ==========================================
RECORDER_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<style>
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; }
  body { margin: 0; padding: 6px 2px; background: transparent; }
  .rec-card {
    border: 2px solid #E2E8F0;
    border-radius: 16px;
    padding: 14px 18px;
    background: #FFFFFF;
    box-shadow: 0 2px 8px rgba(0,0,0,0.04);
    transition: border-color 0.25s ease, background-color 0.25s ease;
  }
  .rec-card.warming { border-color: #F59E0B; background: #FFFBEB; }
  .rec-card.recording { border-color: #EF4444; background: #FEF2F2; }
  .top-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 10px;
  }
  .status-wrap { display: flex; align-items: center; gap: 10px; }
  .led {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #CBD5E1;
    flex-shrink: 0;
  }
  .led.warming {
    background: #F59E0B;
    box-shadow: 0 0 8px rgba(245, 158, 11, 0.7);
  }
  .led.recording {
    background: #EF4444;
    box-shadow: 0 0 12px rgba(239, 68, 68, 0.9);
    animation: pulse 1s infinite;
  }
  @keyframes pulse {
    0% { transform: scale(1); opacity: 1; }
    50% { transform: scale(1.25); opacity: 0.75; }
    100% { transform: scale(1); opacity: 1; }
  }
  .status-text { font-size: 15px; font-weight: 700; color: #334155; }
  .status-text.warming { color: #B45309; }
  .status-text.recording { color: #DC2626; }
  .btn-rec {
    border: none;
    border-radius: 12px;
    padding: 10px 18px;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
    color: #FFFFFF;
    background: #2563EB;
    transition: transform 0.1s ease, background 0.2s ease;
  }
  .btn-rec:hover { background: #1D4ED8; }
  .btn-rec:active { transform: scale(0.98); }
  .btn-rec.warming { background: #D97706; }
  .btn-rec.recording { background: #DC2626; }
  .btn-rec.recording:hover { background: #B91C1C; }
  canvas {
    width: 100%;
    height: 76px;
    display: block;
    border-radius: 10px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
  }
  .err-msg { color: #DC2626; font-size: 13px; margin-top: 6px; display: none; }
</style>
</head>
<body>
<div class="rec-card" id="card">
  <div class="top-row">
    <div class="status-wrap">
      <div class="led" id="led"></div>
      <div class="status-text" id="statusText">버튼을 누르면 1초 뒤 빨간 불이 켜져요</div>
    </div>
    <button class="btn-rec" id="actionBtn" type="button">🎤 눌러서 녹음 시작하기</button>
  </div>
  <canvas id="waveCanvas" width="760" height="76"></canvas>
  <div class="err-msg" id="errMsg"></div>
</div>

<script>
  function sendToStreamlit(type, data) {
    window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: type }, data), "*");
  }
  function setFrameHeight() {
    sendToStreamlit("streamlit:setFrameHeight", { height: document.body.scrollHeight + 8 });
  }
  window.addEventListener("message", function(event) {
    if (event.data && event.data.type === "streamlit:render") {
      setFrameHeight();
    }
  });
  sendToStreamlit("streamlit:componentReady", { apiVersion: 1 });
  setTimeout(setFrameHeight, 80);

  const card = document.getElementById("card");
  const led = document.getElementById("led");
  const statusText = document.getElementById("statusText");
  const actionBtn = document.getElementById("actionBtn");
  const errMsg = document.getElementById("errMsg");
  const canvas = document.getElementById("waveCanvas");
  const ctx = canvas.getContext("2d");

  let state = "idle";
  let audioCtx = null;
  let mediaStream = null;
  let analyser = null;
  let processor = null;
  let pcmChunks = [];
  let inputSampleRate = 44100;
  let warmTimer = null;
  let secTimer = null;
  let elapsedSec = 0;
  let animId = null;

  function drawIdleWave() {
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "#CBD5E1";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(16, h / 2);
    ctx.lineTo(w - 16, h / 2);
    ctx.stroke();
  }
  drawIdleWave();

  function drawLiveWave() {
    if (state === "idle" || !analyser) return;
    animId = requestAnimationFrame(drawLiveWave);

    const w = canvas.width;
    const h = canvas.height;
    const bufferLength = analyser.fftSize;
    const dataArray = new Uint8Array(bufferLength);
    analyser.getByteTimeDomainData(dataArray);

    ctx.clearRect(0, 0, w, h);

    ctx.strokeStyle = "#E2E8F0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, h / 2);
    ctx.lineTo(w, h / 2);
    ctx.stroke();

    ctx.lineWidth = 3;
    ctx.strokeStyle = (state === "recording") ? "#EF4444" : "#F59E0B";
    ctx.beginPath();

    const sliceWidth = w / bufferLength;
    let x = 0;
    for (let i = 0; i < bufferLength; i++) {
      const v = dataArray[i] / 128.0;
      const y = (v * h) / 2;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
      x += sliceWidth;
    }
    ctx.lineTo(w, h / 2);
    ctx.stroke();
  }

  function downsampleBuffer(buffer, sampleRate, outRate) {
    if (outRate >= sampleRate) return buffer;
    const ratio = sampleRate / outRate;
    const newLength = Math.round(buffer.length / ratio);
    const result = new Float32Array(newLength);
    let offsetResult = 0;
    let offsetBuffer = 0;
    while (offsetResult < result.length) {
      const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
      let accum = 0, count = 0;
      for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
        accum += buffer[i];
        count++;
      }
      result[offsetResult] = count > 0 ? accum / count : 0;
      offsetResult++;
      offsetBuffer = nextOffsetBuffer;
    }
    return result;
  }

  function encodeWAV(samples, sampleRate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    function writeString(offset, str) {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    }
    writeString(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeString(8, "WAVE");
    writeString(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(36, "data");
    view.setUint32(40, samples.length * 2, true);

    let offset = 44;
    for (let i = 0; i < samples.length; i++, offset += 2) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return buffer;
  }

  function arrayBufferToBase64(buffer) {
    let binary = "";
    const bytes = new Uint8Array(buffer);
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  async function startRecording() {
    errMsg.style.display = "none";
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AudioContextClass();
      inputSampleRate = audioCtx.sampleRate;

      const source = audioCtx.createMediaStreamSource(mediaStream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.8;

      processor = audioCtx.createScriptProcessor(4096, 1, 1);
      pcmChunks = [];

      processor.onaudioprocess = function(e) {
        if (state === "warming" || state === "recording") {
          const channelData = e.inputBuffer.getChannelData(0);
          pcmChunks.push(new Float32Array(channelData));
        }
      };

      source.connect(analyser);
      analyser.connect(processor);
      processor.connect(audioCtx.destination);

      state = "warming";
      card.className = "rec-card warming";
      led.className = "led warming";
      statusText.className = "status-text warming";
      statusText.textContent = "⏳ 마이크 켜는 중... (1초 뒤 빨간 불이 켜지면 말하세요)";
      actionBtn.className = "btn-rec warming";
      actionBtn.textContent = "⏹️ 녹음 취소";
      drawLiveWave();

      warmTimer = setTimeout(function() {
        if (state !== "warming") return;
        state = "recording";
        elapsedSec = 0;
        card.className = "rec-card recording";
        led.className = "led recording";
        statusText.className = "status-text recording";
        statusText.textContent = "🔴 녹음 중! 지금 또박또박 읽어보세요 (0초)";
        actionBtn.className = "btn-rec recording";
        actionBtn.textContent = "⏹️ 다 읽었어요 (녹음 끝내기)";

        secTimer = setInterval(function() {
          elapsedSec += 1;
          statusText.textContent = `🔴 녹음 중! 지금 또박또박 읽어보세요 (${elapsedSec}초)`;
        }, 1000);
      }, 1000);

    } catch (err) {
      errMsg.textContent = "⚠️ 마이크 권한을 허용해 주세요: " + err.message;
      errMsg.style.display = "block";
      setFrameHeight();
    }
  }

  function stopAndSendRecording() {
    clearTimeout(warmTimer);
    clearInterval(secTimer);
    if (animId) cancelAnimationFrame(animId);

    const prevState = state;
    state = "idle";

    if (processor) { processor.disconnect(); processor = null; }
    if (mediaStream) {
      mediaStream.getTracks().forEach(t => t.stop());
      mediaStream = null;
    }
    if (audioCtx) { audioCtx.close(); audioCtx = null; }

    card.className = "rec-card";
    led.className = "led";
    statusText.className = "status-text";
    actionBtn.className = "btn-rec";
    actionBtn.textContent = "🎤 눌러서 녹음 시작하기";
    drawIdleWave();

    if (prevState === "warming" || pcmChunks.length === 0) {
      statusText.textContent = "빨간 불이 켜진 뒤에 읽고 끝내기 버튼을 눌러주세요!";
      return;
    }

    statusText.textContent = "✅ 녹음 완료! AI 선생님이 확인하고 있어요...";

    let totalLen = 0;
    for (const chunk of pcmChunks) totalLen += chunk.length;
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of pcmChunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }

    const downsampled = downsampleBuffer(merged, inputSampleRate, 16000);
    const wavBuffer = encodeWAV(downsampled, 16000);
    const b64 = arrayBufferToBase64(wavBuffer);

    sendToStreamlit("streamlit:setComponentValue", {
      value: { b64: b64, nonce: String(Date.now()) },
      dataType: "json"
    });
  }

  actionBtn.addEventListener("click", function() {
    if (state === "idle") {
      startRecording();
    } else {
      stopAndSendRecording();
    }
  });
</script>
</body>
</html>
"""

@st.cache_resource
def get_waveform_recorder_component():
    comp_dir = os.path.join(tempfile.gettempdir(), "kst_waveform_recorder_v2")
    os.makedirs(comp_dir, exist_ok=True)
    index_path = os.path.join(comp_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(RECORDER_HTML)
    return components.declare_component("kst_waveform_recorder_v2", path=comp_dir)

waveform_recorder = get_waveform_recorder_component()

def render_waveform_mic(key: str):
    """새로운 녹음이 완료되었을 때만 WAV 바이트를 반환"""
    res = waveform_recorder(key=key, default=None)
    if isinstance(res, dict) and res.get("b64") and res.get("nonce"):
        nonce_key = f"_handled_nonce_{key}"
        if st.session_state.get(nonce_key) != res["nonce"]:
            st.session_state[nonce_key] = res["nonce"]
            return base64.b64decode(res["b64"])
    return None

def count_speech_bursts(wav_bytes: bytes, silence_sec_threshold: float = 0.55) -> int:
    """녹음된 WAV 파형에서 긴 쉼(무음 구간)으로 나뉜 발화 덩어리 개수를 계산"""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
            samples = struct.unpack(f"<{len(frames)//2}h", frames)
            if not samples:
                return 0
            
            win = max(1, int(rate * 0.05))
            energies = []
            for i in range(0, len(samples), win):
                chunk = samples[i:i+win]
                rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
                energies.append(rms)
            
            peak = max(energies) if energies else 0
            if peak < 250:
                return 0
            
            thresh = max(250.0, peak * 0.14)
            active = [e > thresh for e in energies]
            
            if not any(active):
                return 0
            first_idx = active.index(True)
            last_idx = len(active) - 1 - active[::-1].index(True)
            trimmed = active[first_idx:last_idx+1]
            
            min_silence_windows = int(silence_sec_threshold / 0.05)
            bursts = 1
            silent_run = 0
            for is_speech in trimmed:
                if not is_speech:
                    silent_run += 1
                else:
                    if silent_run >= min_silence_windows:
                        bursts += 1
                    silent_run = 0
            return bursts
    except Exception:
        return 0

# ==========================================
# 0-2. 음성 자료 지원(TTS 읽어주기) 헬퍼
# ==========================================
def play_tts_audio(text_to_read: str, speed: float = 0.82):
    """텍스트를 초등 저학년 속도에 맞춰 음성(MP3)으로 변환해 재생"""
    if "tts_cache" not in st.session_state:
        st.session_state.tts_cache = {}
    
    cache_key = f"{speed}:{text_to_read}"
    if cache_key not in st.session_state.tts_cache:
        with st.spinner("🔊 선생님 목소리를 준비하고 있어요..."):
            speech = client.audio.speech.create(
                model="tts-1",
                voice="nova",
                input=text_to_read,
                speed=speed
            )
            st.session_state.tts_cache[cache_key] = speech.content
            
    audio_bytes = st.session_state.tts_cache[cache_key]
    if "autoplay" in inspect.signature(st.audio).parameters:
        st.audio(audio_bytes, format="audio/mp3", autoplay=True)
    else:
        st.audio(audio_bytes, format="audio/mp3")

# ==========================================
# 1. 한 글자 발음 연습 데이터 (초등 1·2학년 교과서 및 생활 한 글자 낱말 통합)
# ==========================================
CHOSUNG = ['ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ']
JUNGSUNG = ['ㅏ', 'ㅐ', 'ㅑ', 'ㅒ', 'ㅓ', 'ㅔ', 'ㅕ', 'ㅖ', 'ㅗ', 'ㅘ', 'ㅙ', 'ㅚ', 'ㅛ', 'ㅜ', 'ㅝ', 'ㅞ', 'ㅟ', 'ㅠ', 'ㅡ', 'ㅢ', 'ㅣ']
JONGSUNG = ['', 'ㄱ', 'ㄲ', 'ㄳ', 'ㄴ', 'ㄵ', 'ㄶ', 'ㄷ', 'ㄹ', 'ㄺ', 'ㄻ', 'ㄼ', 'ㄽ', 'ㄾ', 'ㄿ', 'ㅀ', 'ㅁ', 'ㅂ', 'ㅄ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ']

# 받침 없는 한 글자 낱말 + 받침 있는 한 글자 낱말 (교과서·일상 생활 명사)
SINGLE_CHAR_WORDS = [
    # 받침 없는 한 글자 낱말
    "개", "게", "귀", "나", "너", "다", "두", "뒤", "매", "모",
    "무", "배", "벼", "비", "새", "소", "수", "시", "차", "초",
    "코", "키", "파", "포", "피", "해", "혀", "호",
    # 받침 있는 한 글자 낱말
    "강", "공", "국", "글", "김", "길", "꿈", "눈", "달", "돌",
    "동", "땅", "떡", "말", "물", "문", "발", "밤", "밥", "방",
    "별", "병", "봄", "북", "불", "빵", "산", "상", "섬", "손",
    "술", "실", "약", "양", "왕", "용", "원", "월", "입", "집",
    "창", "책", "춤", "콩", "탑", "팔", "풀", "학", "힘"
]

def generate_word(exclude_word=None):
    """교과서·생활 한 글자 낱말 목록에서 직전 글자와 겹치지 않게 랜덤 반환"""
    while True:
        word = random.choice(SINGLE_CHAR_WORDS)
        if word != exclude_word:
            return word

def decompose_syllable(char: str):
    code = ord(char) - 0xAC00
    cho = CHOSUNG[code // 588]
    jung = JUNGSUNG[(code % 588) // 28]
    jong = JONGSUNG[code % 28]
    return cho, jung, jong

# ==========================================
# 2. 띄어 읽기 연습 데이터 (초등 1~2학년 수준 2어절 / 3어절)
# ==========================================
SENTENCES_2_EOJEOL = [
    "나비가 날아간다.",
    "강아지가 달린다.",
    "꽃이 피었습니다.",
    "구름이 흘러간다.",
    "바람이 붑니다.",
    "아기가 웃습니다.",
    "새가 노래한다.",
    "비가 내립니다.",
    "사과가 맛있습니다.",
    "학교에 갑니다.",
    "책을 읽습니다.",
    "친구를 만났습니다.",
    "별이 반짝인다.",
    "나무가 자랍니다.",
    "고양이가 잠잔다."
]

SENTENCES_3_EOJEOL = [
    "아버지가 방에 들어가신다.",
    "아기가 방에서 놀아요.",
    "동생이 우유를 마신다.",
    "고양이가 생선을 먹는다.",
    "선생님이 책을 읽으신다.",
    "친구가 공을 던진다.",
    "엄마가 사과를 깎으신다.",
    "다람쥐가 도토리를 줍는다.",
    "개구리가 연못에 빠졌다.",
    "하늘에 무지개가 떴다.",
    "아이들이 운동장에서 논다.",
    "참새가 나무에 앉았다.",
    "할머니가 꽃을 가꾸신다.",
    "우리가 교실을 청소한다.",
    "형아가 연을 날린다."
]

def generate_sentence(stage, exclude_sentence=None):
    pool = SENTENCES_2_EOJEOL if stage == 1 else SENTENCES_3_EOJEOL
    while True:
        sentence = random.choice(pool)
        if sentence != exclude_sentence:
            return sentence

def format_slash_hint(sentence):
    """문장의 의미단위(어절) 사이에 빗금(/)을 삽입하여 반환"""
    end_punct = sentence[-1] if sentence[-1] in [".", "!", "?"] else ""
    body = sentence[:-1] if end_punct else sentence
    return " / ".join(body.split()) + end_punct

def format_phrased_tts_text(sentence):
    """TTS가 의미단위(어절)마다 실제로 숨을 고르며 끊어 읽도록 쉼표 간격 부여"""
    end_punct = sentence[-1] if sentence[-1] in [".", "!", "?"] else "."
    body = sentence[:-1] if sentence[-1] in [".", "!", "?"] else sentence
    return ", ".join(body.split()) + end_punct

# ==========================================
# 3. 교과서 긴 글 읽기 데이터 (짧은 문단 3문장 / 긴 문단 4문장)
# ==========================================
PARAGRAPHS_SHORT = [
    {
        "unit": "1학년 국어 · 나와 가족",
        "sentences": [
            "우리 가족은 모두 네 명입니다.",
            "아침마다 다 같이 모여 맛있게 밥을 먹습니다.",
            "나는 우리 가족을 정말 사랑합니다."
        ]
    },
    {
        "unit": "1학년 국어 · 학교와 이웃",
        "sentences": [
            "아침에 일찍 일어나 가방을 메고 학교에 갑니다.",
            "교실 문을 열고 친구들에게 반갑게 인사합니다.",
            "오늘도 선생님과 재미있는 공부를 합니다."
        ]
    },
    {
        "unit": "1학년 국어 · 문장 부호 살려 읽기",
        "sentences": [
            "봄비가 촉촉하게 내립니다.",
            "땅속에서 작은 새싹이 고개를 내밉니다.",
            "와, 노란 개나리꽃도 활짝 피었습니다!"
        ]
    },
    {
        "unit": "1학년 국어 · 자연과 동물",
        "sentences": [
            "하얀 토끼가 풀밭에서 깡충깡충 뜁니다.",
            "귀를 쫑긋 세우고 주위를 둘러봅니다.",
            "달콤한 당근을 찾았는지 기분이 좋아 보입니다."
        ]
    },
    {
        "unit": "1학년 국어 · 바른 생활",
        "sentences": [
            "점심시간에 친구들과 운동장에서 공놀이를 했습니다.",
            "종이 울리자 손을 깨끗이 씻고 교실로 들어왔습니다.",
            "자리에 바르게 앉아 다음 수업을 준비합니다."
        ]
    }
]

PARAGRAPHS_LONG = [
    {
        "unit": "2학년 국어 · 겪은 일 나타내기",
        "sentences": [
            "주말에 가족과 함께 가까운 공원에 다녀왔습니다.",
            "시원한 바람이 불어서 산책하기에 딱 좋았습니다.",
            "연못 위에서 헤엄치는 오리 가족도 보았습니다.",
            "다음에 또 놀러 오자고 약속하며 집으로 돌아왔습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 분위기를 살려 읽기",
        "sentences": [
            "깊은 밤 숲속에 조용히 달빛이 비칩니다.",
            "부엉이 한 마리가 나뭇가지에 앉아 노래를 부릅니다.",
            "풀벌레들도 작은 목소리로 장단을 맞춥니다.",
            "숲속 친구들이 모두 행복한 꿈을 꾸며 잠이 듭니다."
        ]
    },
    {
        "unit": "2학년 국어 · 마음을 전해요",
        "sentences": [
            "친구가 미술 시간에 색연필을 빌려주었습니다.",
            "덕분에 멋진 그림을 끝까지 완성할 수 있었습니다.",
            "나는 친구에게 고맙다고 진심을 담아 말했습니다.",
            "서로 돕고 배려하니 우리 반이 더욱 따뜻해졌습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 장면을 상상하며",
        "sentences": [
            "여름 방학에 할머니 댁 마당에서 수박을 먹었습니다.",
            "빨갛고 시원한 수박이 입안에서 사르르 녹았습니다.",
            "밤하늘에는 반짝이는 별들이 가득 떠 있었습니다.",
            "평상에 누워 별자리를 찾던 시간이 오래 기억에 남습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 서로 존중해요",
        "sentences": [
            "친구와 이야기할 때는 상대방의 눈을 바라봅니다.",
            "친구가 말을 마칠 때까지 끝까지 귀 기울여 듣습니다.",
            "고운 말로 대답하면 듣는 사람도 기분이 좋아집니다.",
            "우리는 서로의 마음을 아끼는 멋진 이학년입니다."
        ]
    }
]

def generate_paragraph(stage, exclude_text=None):
    pool = PARAGRAPHS_SHORT if stage == 1 else PARAGRAPHS_LONG
    while True:
        item = random.choice(pool)
        full_text = " ".join(item["sentences"])
        if full_text != exclude_text:
            return item

def normalize_korean_only(text: str) -> str:
    return re.sub(r"[^가-힣0-9]", "", text)

def evaluate_paragraph_reading(target_sentences, spoken_text):
    target_full = " ".join(target_sentences)
    norm_target = normalize_korean_only(target_full)
    norm_spoken = normalize_korean_only(spoken_text)
    
    if not norm_spoken:
        return 0.0, []
    
    ratio = SequenceMatcher(None, norm_target, norm_spoken).ratio()
    accuracy = round(ratio * 100, 1)
    
    target_words = [re.sub(r"[^\w가-힣]", "", w) for w in target_full.split()]
    spoken_words = [re.sub(r"[^\w가-힣]", "", w) for w in spoken_text.split()]
    
    missing_or_wrong = []
    for tw in target_words:
        if not tw:
            continue
        if tw in spoken_words or tw in norm_spoken:
            continue
        best_sim = max([SequenceMatcher(None, tw, sw).ratio() for sw in spoken_words], default=0.0)
        if best_sim < 0.7:
            missing_or_wrong.append(tw)
            
    return accuracy, missing_or_wrong

# ==========================================
# 4. 수학 학습 데이터 (크기 비교 및 문장제)
# ==========================================
def generate_compare_numbers(stage, exclude_pair=None):
    while True:
        if stage == 1:
            a = random.randint(1, 9)
            b = a if random.random() < 0.15 else random.randint(1, 9)
        elif stage == 2:
            one_digit = random.randint(1, 9)
            two_digit = random.randint(10, 99)
            if random.choice([True, False]):
                a, b = one_digit, two_digit
            else:
                a, b = two_digit, one_digit
        else:
            if random.random() < 0.5:
                tens = random.randint(1, 9)
                a = tens * 10 + random.randint(0, 9)
                b = tens * 10 + random.randint(0, 9)
            else:
                a = random.randint(10, 99)
                b = random.randint(10, 99)
        
        if (a, b) != exclude_pair:
            return (a, b)

WORD_PROBLEMS = [
    {"text": "사과가 3개, 배가 2개 있습니다. 모두 몇 개일까요?", "n1": 3, "op": "+", "n2": 2, "ans": 5, "e1": "🍎", "e2": "🍐"},
    {"text": "딸기가 4개, 바나나가 5개 있습니다. 과일은 모두 몇 개일까요?", "n1": 4, "op": "+", "n2": 5, "ans": 9, "e1": "🍓", "e2": "🍌"},
    {"text": "강아지 2마리와 고양이 4마리가 놀고 있습니다. 동물은 모두 몇 마리일까요?", "n1": 2, "op": "+", "n2": 4, "ans": 6, "e1": "🐶", "e2": "🐱"},
    {"text": "빨간 풍선 5개와 파란 풍선 3개가 있습니다. 풍선은 모두 몇 개일까요?", "n1": 5, "op": "+", "n2": 3, "ans": 8, "e1": "🎈", "e2": "🔵"},
    {"text": "연필이 6자루, 공책이 2권 있습니다. 학용품은 모두 몇 개일까요?", "n1": 6, "op": "+", "n2": 2, "ans": 8, "e1": "✏️", "e2": "📒"},
    {"text": "병아리 4마리가 있었는데 3마리가 더 왔습니다. 병아리는 모두 몇 마리일까요?", "n1": 4, "op": "+", "n2": 3, "ans": 7, "e1": "🐤", "e2": "🐤"},
    {"text": "축구공이 3개, 농구공이 3개 있습니다. 공은 모두 몇 개일까요?", "n1": 3, "op": "+", "n2": 3, "ans": 6, "e1": "⚽", "e2": "🏀"},
    {"text": "사탕이 6개 있었습니다. 그중에서 2개를 먹었습니다. 남은 사탕은 몇 개일까요?", "n1": 6, "op": "-", "n2": 2, "ans": 4, "e1": "🍬", "e2": "🍬"},
    {"text": "주차장에 자동차가 7대 있었습니다. 3대가 떠났다면 남은 자동차는 몇 대일까요?", "n1": 7, "op": "-", "n2": 3, "ans": 4, "e1": "🚗", "e2": "🚗"},
    {"text": "쿠키가 8개 있었습니다. 동생에게 5개를 주었습니다. 남은 쿠키는 몇 개일까요?", "n1": 8, "op": "-", "n2": 5, "ans": 3, "e1": "🍪", "e2": "🍪"},
    {"text": "꽃밭에 나비가 5마리 앉아 있었습니다. 2마리가 날아갔습니다. 남은 나비는 몇 마리일까요?", "n1": 5, "op": "-", "n2": 2, "ans": 3, "e1": "🦋", "e2": "🦋"},
    {"text": "토끼가 당근 9개를 가지고 있었습니다. 4개를 먹었다면 남은 당근은 몇 개일까요?", "n1": 9, "op": "-", "n2": 4, "ans": 5, "e1": "🥕", "e2": "🥕"},
    {"text": "초콜릿이 7개, 사탕이 4개 있습니다. 초콜릿이 사탕보다 몇 개 더 많을까요?", "n1": 7, "op": "-", "n2": 4, "ans": 3, "e1": "🍫", "e2": "🍬"},
    {"text": "귤이 8개, 복숭아가 3개 있습니다. 귤이 복숭아보다 몇 개 더 많을까요?", "n1": 8, "op": "-", "n2": 3, "ans": 5, "e1": "🍊", "e2": "🍑"}
]

def generate_word_problem(exclude_text=None):
    while True:
        prob = random.choice(WORD_PROBLEMS)
        if prob["text"] != exclude_text:
            return prob

# ==========================================
# 5. 실제 학습 이력 기록(Logging) 함수 (한국 시간 KST 적용)
# ==========================================
def log_attempt(subject, activity, question, student_answer, is_correct, error_type, hint_used=False, tts_used=False):
    s_info = st.session_state.student_info or {"grade": "미입력", "class": "미입력", "number": 0, "name": "미입력"}
    student_label = f"{s_info['grade']} {s_info['class']} {s_info['number']}번 {s_info['name']}"
    
    support_tags = []
    if hint_used:
        support_tags.append("의미단위/시각힌트")
    if tts_used:
        support_tags.append("음성지원")
    support_str = ", ".join(support_tags) if support_tags else "미사용"
    
    st.session_state.learning_logs.insert(0, {
        "시간(KST)": get_kst_now().strftime("%Y-%m-%d %H:%M:%S"),
        "학년": s_info["grade"],
        "반": s_info["class"],
        "번호": s_info["number"],
        "이름": s_info["name"],
        "학생 식별": student_label,
        "영역": subject,
        "활동": activity,
        "문제": question,
        "학생 응답": student_answer,
        "결과": "정답" if is_correct else "오답",
        "오류 유형": "없음" if is_correct else error_type,
        "힌트 사용": support_str
    })

# ==========================================
# 세션 상태(Session State) 초기화
# ==========================================
if "student_info" not in st.session_state:
    st.session_state.student_info = None

if "learning_logs" not in st.session_state:
    st.session_state.learning_logs = []

# [국어 1] 한 글자 발음 연습 상태
if "k1_streak" not in st.session_state:
    st.session_state.k1_streak = 0
if "k1_target" not in st.session_state:
    st.session_state.k1_target = generate_word()
if "k1_solved" not in st.session_state:
    st.session_state.k1_solved = False
if "k1_q_count" not in st.session_state:
    st.session_state.k1_q_count = 0
if "k1_last_spoken" not in st.session_state:
    st.session_state.k1_last_spoken = ""
if "k1_tts_used" not in st.session_state:
    st.session_state.k1_tts_used = False

# [국어 2] 띄어 읽기 연습 상태
if "k2_stage" not in st.session_state:
    st.session_state.k2_stage = 1
if "k2_target" not in st.session_state:
    st.session_state.k2_target = generate_sentence(1)
if "k2_solved" not in st.session_state:
    st.session_state.k2_solved = False
if "k2_q_count" not in st.session_state:
    st.session_state.k2_q_count = 0
if "k2_last_spoken" not in st.session_state:
    st.session_state.k2_last_spoken = ""
if "show_slash_hint" not in st.session_state:
    st.session_state.show_slash_hint = False
if "k2_tts_used" not in st.session_state:
    st.session_state.k2_tts_used = False

# [국어 3] 긴 글 읽기 연습 상태
if "k3_stage" not in st.session_state:
    st.session_state.k3_stage = 1
if "k3_target" not in st.session_state:
    st.session_state.k3_target = generate_paragraph(1)
if "k3_solved" not in st.session_state:
    st.session_state.k3_solved = False
if "k3_q_count" not in st.session_state:
    st.session_state.k3_q_count = 0
if "k3_last_spoken" not in st.session_state:
    st.session_state.k3_last_spoken = ""
if "k3_last_acc" not in st.session_state:
    st.session_state.k3_last_acc = 0.0
if "k3_show_guide" not in st.session_state:
    st.session_state.k3_show_guide = False
if "k3_tts_used" not in st.session_state:
    st.session_state.k3_tts_used = False

# [수학 1] 크기 비교 상태
if "m1_stage" not in st.session_state:
    st.session_state.m1_stage = 1
if "m1_pair" not in st.session_state:
    st.session_state.m1_pair = generate_compare_numbers(1)
if "m1_solved" not in st.session_state:
    st.session_state.m1_solved = False
if "m1_q_count" not in st.session_state:
    st.session_state.m1_q_count = 0

# [수학 2] 문장제 상태
if "m2_prob" not in st.session_state:
    st.session_state.m2_prob = WORD_PROBLEMS[0]
if "m2_show_hint" not in st.session_state:
    st.session_state.m2_show_hint = False
if "m2_solved" not in st.session_state:
    st.session_state.m2_solved = False
if "m2_q_count" not in st.session_state:
    st.session_state.m2_q_count = 0

def reset_student_progress():
    st.session_state.k1_streak = 0
    st.session_state.k1_target = generate_word()
    st.session_state.k1_solved = False
    st.session_state.k1_last_spoken = ""
    st.session_state.k1_tts_used = False
    st.session_state.k1_q_count += 1
    
    st.session_state.k2_stage = 1
    st.session_state.k2_target = generate_sentence(1)
    st.session_state.k2_solved = False
    st.session_state.k2_last_spoken = ""
    st.session_state.show_slash_hint = False
    st.session_state.k2_tts_used = False
    st.session_state.k2_q_count += 1
    
    st.session_state.k3_stage = 1
    st.session_state.k3_target = generate_paragraph(1)
    st.session_state.k3_solved = False
    st.session_state.k3_last_spoken = ""
    st.session_state.k3_last_acc = 0.0
    st.session_state.k3_show_guide = False
    st.session_state.k3_tts_used = False
    st.session_state.k3_q_count += 1
    
    st.session_state.m1_stage = 1
    st.session_state.m1_pair = generate_compare_numbers(1)
    st.session_state.m1_solved = False
    st.session_state.m1_q_count += 1
    
    st.session_state.m2_prob = WORD_PROBLEMS[0]
    st.session_state.m2_show_hint = False
    st.session_state.m2_solved = False
    st.session_state.m2_q_count += 1

# --- 왼쪽 사이드바 (메뉴 선택) ---
st.sidebar.title("메뉴 선택")
mode = st.sidebar.radio("어디로 들어갈까요?", ["학생용", "교사용"])

# ==========================================
# 1. 학생용 화면
# ==========================================
if mode == "학생용":
    # ------------------------------------------
    # [STEP 0] 학생 정보(학년, 반, 번호, 이름) 입력창
    # ------------------------------------------
    if st.session_state.student_info is None:
        st.title("🎒 즐거운 배움터 입장하기")
        st.write("공부를 시작하기 전에 **학년, 반, 번호, 이름**을 입력해 주세요! 선생님이 학습 기록을 확인할 수 있어요.")
        
        with st.form("student_login_form"):
            col1, col2, col3, col4 = st.columns([1.2, 1.2, 1.2, 2])
            with col1:
                grade_in = st.selectbox("학년", ["1학년", "2학년"])
            with col2:
                class_in = st.selectbox("반", [f"{i}반" for i in range(1, 11)])
            with col3:
                number_in = st.number_input("번호", min_value=1, max_value=40, value=1, step=1)
            with col4:
                name_in = st.text_input("이름", placeholder="예: 김민준")
            
            submitted = st.form_submit_button("🚀 학습 시작하기", type="primary", use_container_width=True)
            
            if submitted:
                if name_in.strip() == "":
                    st.warning("⚠️ 이름을 입력해 주세요!")
                else:
                    st.session_state.student_info = {
                        "grade": grade_in,
                        "class": class_in,
                        "number": int(number_in),
                        "name": name_in.strip()
                    }
                    reset_student_progress()
                    st.rerun()
    
    # ------------------------------------------
    # [STEP 1] 학생 정보 입력 완료 후 학습 화면
    # ------------------------------------------
    else:
        s_info = st.session_state.student_info
        
        top_col1, top_col2 = st.columns([4, 1.2])
        with top_col1:
            st.title("🎒 즐거운 배움터")
            st.markdown(f"👋 **{s_info['grade']} {s_info['class']} {s_info['number']}번 {s_info['name']}** 학생, 오늘도 힘차게 공부해 보자!")
        with top_col2:
            st.write("")
            if st.button("🔄 학생 변경", use_container_width=True):
                st.session_state.student_info = None
                st.rerun()
        
        tab_korean, tab_math = st.tabs(["📖 국어", "🧮 수학"])
        
        # ==========================================
        # --- 국어 학습 탭 ---
        # ==========================================
        with tab_korean:
            korean_choice = st.radio(
                "어떤 연습을 할까요?",
                ["1. 한 글자 발음 연습", "2. 띄어 읽기 연습", "3. 긴 글 읽기 연습"],
                horizontal=True
            )
            st.divider()
            
            # ------------------------------------------
            # [국어 1] 한 글자 발음 연습 (교과서·생활 한 글자 낱말 통합)
            # ------------------------------------------
            if korean_choice == "1. 한 글자 발음 연습":
                st.subheader("1. 한 글자 발음 연습")
                
                col_stat1, col_stat2 = st.columns([3, 1])
                with col_stat1:
                    st.write("교과서와 생활에서 자주 쓰는 한 글자 낱말(받침 없는 글자 · 받침 있는 글자)을 소리를 듣고 또박또박 발음해 보자!")
                with col_stat2:
                    st.metric(label="연속 정답 기록", value=f"{st.session_state.k1_streak}개 연속")
                
                target_word = st.session_state.k1_target
                t_cho, t_jung, t_jong = decompose_syllable(target_word)
                
                st.markdown(
                    f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 14px; margin: 10px 0;'>"
                    f"<h1 style='text-align: center; font-size: 110px; margin: 0; color: #0F172A;'>{target_word}</h1>"
                    f"</div>",
                    unsafe_allow_html=True
                )
                
                # 🔊 음성 지원 도구 바 (글자 전체 듣기 + 글자 짜임별 듣기)
                tts_c1, tts_c2 = st.columns(2)
                with tts_c1:
                    if st.button("🔊 글자 소리 들어보기", key=f"k1_tts_btn_{st.session_state.k1_q_count}", use_container_width=True):
                        st.session_state.k1_tts_used = True
                        play_tts_audio(target_word, speed=0.8)
                with tts_c2:
                    if st.button("🧩 글자 짜임별 소리 듣기 (초·중·종성)", key=f"k1_parts_btn_{st.session_state.k1_q_count}", use_container_width=True):
                        st.session_state.k1_tts_used = True
                        if t_jong:
                            parts_desc = f"첫소리 {t_cho}, 가운뎃소리 {t_jung}, 받침 {t_jong}. 합치면, {target_word}"
                        else:
                            parts_desc = f"첫소리 {t_cho}, 가운뎃소리 {t_jung}. 합치면, {target_word}"
                        play_tts_audio(parts_desc, speed=0.82)
                
                st.write("")
                
                if st.session_state.k1_solved:
                    if st.session_state.k1_last_spoken:
                        st.info(f"🎤 학생이 낸 소리: **{st.session_state.k1_last_spoken}**")
                    
                    st.success("🎉 참 잘했어요! 한 글자 낱말을 정확하게 발음했네요!")
                    
                    if st.button("➡️ 다음 글자 연습하기", type="primary", use_container_width=True):
                        st.session_state.k1_target = generate_word(exclude_word=target_word)
                        st.session_state.k1_solved = False
                        st.session_state.k1_last_spoken = ""
                        st.session_state.k1_tts_used = False
                        st.session_state.k1_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 소리를 먼저 들어본 뒤, 녹음 버튼을 누르고 **1초 후 빨간 불이 켜지면** 또박또박 읽어보세요!")
                    
                    audio_bytes = render_waveform_mic(key=f"k_mic_1_{st.session_state.k1_q_count}")
                    
                    if audio_bytes:
                        st.audio(audio_bytes, format="audio/wav")
                        
                        with st.spinner("AI 선생님이 목소리를 듣고 있어요... 🤖"):
                            audio_file = io.BytesIO(audio_bytes)
                            audio_file.name = "record.wav"
                            
                            try:
                                stt_prompt = "초등학교 1, 2학년 국어 낱말 발음 연습입니다. 받침 없는 한 글자와 받침 있는 한 글자 낱말을 또박또박 읽은 소리입니다."
                                
                                transcript = client.audio.transcriptions.create(
                                    model="whisper-1", 
                                    file=audio_file,
                                    language="ko",
                                    prompt=stt_prompt
                                )
                                
                                spoken_text = transcript.text.strip()
                                st.info(f"🎤 학생이 낸 소리: **{spoken_text}**")
                                
                                hangul_chars = [ch for ch in spoken_text if '가' <= ch <= '힣']
                                
                                if len(hangul_chars) > 0:
                                    counts = Counter(hangul_chars)
                                    max_count = counts.most_common(1)[0][1]
                                    
                                    if counts[target_word] == max_count:
                                        log_attempt("국어", "한 글자 발음 연습", target_word, spoken_text, True, "없음", tts_used=st.session_state.k1_tts_used)
                                        st.session_state.k1_solved = True
                                        st.session_state.k1_last_spoken = spoken_text
                                        st.session_state.k1_streak += 1
                                        st.rerun()
                                    else:
                                        st.session_state.k1_streak = 0
                                        spoken_char = counts.most_common(1)[0][0]
                                        spoken_cho, spoken_jung, spoken_jong = decompose_syllable(spoken_char)
                                        
                                        cho_ok = (spoken_cho == t_cho)
                                        jung_ok = (spoken_jung == t_jung)
                                        jong_ok = (spoken_jong == t_jong)
                                        
                                        wrong_parts = []
                                        if not cho_ok:
                                            wrong_parts.append("자음(첫소리)")
                                        if not jung_ok:
                                            wrong_parts.append("모음(가운뎃소리)")
                                        if not jong_ok:
                                            wrong_parts.append("받침(끝소리)")
                                        
                                        wrong_desc = ", ".join(wrong_parts)
                                        log_attempt("국어", "한 글자 발음 연습", target_word, spoken_char, False, f"{wrong_desc} 오류", tts_used=st.session_state.k1_tts_used)
                                        st.error(f"💡 '{spoken_char}'(으)로 들렸어요! **{wrong_desc}** 부분을 구별해서 다시 읽어볼까요?")
                                        
                                        cho_html = f"<span style='color: red;'>{t_cho}</span>" if not cho_ok else t_cho
                                        jung_html = f"<span style='color: blue;'>{t_jung}</span>" if not jung_ok else t_jung
                                        
                                        if t_jong != "":
                                            jong_html = f"<span style='color: #2E8B57;'>{t_jong}</span>" if not jong_ok else t_jong
                                            st.markdown(f"<h3 style='text-align: center;'>정답은 {cho_html} + {jung_html} + {jong_html} 예요. 위 소리 듣기 버튼을 눌러 비교해 보세요!</h3>", unsafe_allow_html=True)
                                        else:
                                            st.markdown(f"<h3 style='text-align: center;'>정답은 받침 없는 {cho_html} + {jung_html} 예요. 위 소리 듣기 버튼을 눌러 비교해 보세요!</h3>", unsafe_allow_html=True)
                                else:
                                    st.error("💡 무슨 말인지 잘 못 들었어요. 빨간 불이 켜진 뒤 다시 크고 또박또박 말해볼까요?")
                                    
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.warning("⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 연결과 권한을 확인해 주세요!")
                                else:
                                    st.error(f"❌ 시스템 오류가 발생했습니다: {e}")
                    
                    st.write("")
                    if st.button("🔄 다른 글자로 바꾸기", key="skip_word_btn"):
                        st.session_state.k1_target = generate_word(exclude_word=target_word)
                        st.session_state.k1_tts_used = False
                        st.session_state.k1_q_count += 1
                        st.rerun()

            # ------------------------------------------
            # [국어 2] 띄어 읽기 연습
            # ------------------------------------------
            elif korean_choice == "2. 띄어 읽기 연습":
                st.subheader("2. 띄어 읽기 연습")
                
                eojeol_options = ["1단계: 2어절 문장 (예: 나비가 날아간다)", "2단계: 3어절 문장 (예: 아버지가 방에 들어가신다)"]
                selected_eojeol_label = st.radio(
                    "연습할 문장 길이를 선택하세요:",
                    eojeol_options,
                    index=st.session_state.k2_stage - 1,
                    horizontal=True
                )
                selected_eojeol_stage = 1 if selected_eojeol_label == eojeol_options[0] else 2
                
                if selected_eojeol_stage != st.session_state.k2_stage:
                    st.session_state.k2_stage = selected_eojeol_stage
                    st.session_state.k2_target = generate_sentence(selected_eojeol_stage)
                    st.session_state.k2_solved = False
                    st.session_state.k2_last_spoken = ""
                    st.session_state.show_slash_hint = False
                    st.session_state.k2_tts_used = False
                    st.session_state.k2_q_count += 1
                    st.rerun()
                
                st.write("의미단위(`/`)가 표시된 곳에서 숨을 살짝 고르며 뜻이 잘 통하게 읽어보자!")
                
                target_sentence = st.session_state.k2_target
                slashed_sentence = format_slash_hint(target_sentence)
                
                if st.session_state.show_slash_hint:
                    st.markdown(
                        f"<div style='background-color: #FFF9EB; border: 2px solid #F59E0B; border-radius: 16px; padding: 24px; margin: 12px 0; text-align: center;'>"
                        f"<div style='font-size: 14px; font-weight: 700; color: #B45309; margin-bottom: 6px;'>✂️ 의미단위(/) 끊어 읽기 표시</div>"
                        f"<h2 style='margin: 0; font-size: 36px; color: #D97706;'>{slashed_sentence}</h2>"
                        f"</div>",
                        unsafe_allow_html=True
                    )
                else:
                    st.markdown(
                        f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 24px; margin: 12px 0; text-align: center;'>"
                        f"<h2 style='margin: 0; font-size: 36px; color: #0F172A;'>{target_sentence}</h2>"
                        f"</div>",
                        unsafe_allow_html=True
                    )
                
                sup_c1, sup_c2 = st.columns(2)
                with sup_c1:
                    if st.button("🔊 의미단위로 끊어 소리 듣기", key=f"k2_tts_btn_{st.session_state.k2_q_count}", use_container_width=True):
                        st.session_state.k2_tts_used = True
                        phrased_text = format_phrased_tts_text(target_sentence)
                        play_tts_audio(phrased_text, speed=0.8)
                with sup_c2:
                    slash_btn_label = "📖 의미단위(/) 표시 숨기기" if st.session_state.show_slash_hint else "✂️ 의미단위(/) 끊어 읽기 표시 보기"
                    if st.button(slash_btn_label, key=f"k2_slash_toggle_{st.session_state.k2_q_count}", use_container_width=True):
                        st.session_state.show_slash_hint = not st.session_state.show_slash_hint
                        st.rerun()
                
                st.write("")
                
                if st.session_state.k2_solved:
                    if st.session_state.k2_last_spoken:
                        st.info(f"🎤 학생이 낸 소리: **{st.session_state.k2_last_spoken}**")
                    st.success("🎉 참 잘했어요! 의미단위에 맞게 띄어 읽어서 문장 뜻이 정확하게 전달되네요!")
                    
                    if st.button("➡️ 다음 문장 연습하기", type="primary", use_container_width=True):
                        st.session_state.k2_target = generate_sentence(st.session_state.k2_stage, exclude_sentence=target_sentence)
                        st.session_state.k2_solved = False
                        st.session_state.k2_last_spoken = ""
                        st.session_state.show_slash_hint = False
                        st.session_state.k2_tts_used = False
                        st.session_state.k2_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 **의미단위(/) 표시**나 **끊어 소리 듣기**를 먼저 활용해 본 뒤, 녹음 버튼을 누르고 읽어보세요!")
                    
                    audio_bytes_2 = render_waveform_mic(key=f"k_mic_2_{st.session_state.k2_q_count}")
                    
                    if audio_bytes_2:
                        st.audio(audio_bytes_2, format="audio/wav")
                        
                        with st.spinner("AI 선생님이 띄어 읽기를 분석하고 있어요... 🤖"):
                            audio_file_2 = io.BytesIO(audio_bytes_2)
                            audio_file_2.name = "record_2.wav"
                            
                            try:
                                transcript_2 = client.audio.transcriptions.create(
                                    model="whisper-1", 
                                    file=audio_file_2,
                                    language="ko",
                                    prompt="어린이가 끊어 읽는 곳에 따라 띄어쓰기를 구분하여 받아씁니다."
                                )
                                
                                spoken_text_2 = transcript_2.text.strip()
                                clean_spoken_2 = re.sub(r"[.,!?]", "", spoken_text_2).strip()
                                clean_target_2 = re.sub(r"[.,!?]", "", target_sentence).strip()
                                
                                st.info(f"🎤 학생이 낸 소리: **{clean_spoken_2}**")
                                
                                spoken_words = clean_spoken_2.split()
                                target_words = clean_target_2.split()
                                
                                speech_bursts = count_speech_bursts(audio_bytes_2, silence_sec_threshold=0.55)
                                unnatural_mid_pause = (speech_bursts > len(target_words))
                                
                                if spoken_words == target_words and not unnatural_mid_pause:
                                    log_attempt("국어", "띄어 읽기 연습", target_sentence, clean_spoken_2, True, "없음", hint_used=st.session_state.show_slash_hint, tts_used=st.session_state.k2_tts_used)
                                    st.session_state.k2_solved = True
                                    st.session_state.k2_last_spoken = clean_spoken_2
                                    st.rerun()
                                else:
                                    err_type = "띄어 읽기 오류"
                                    log_attempt("국어", "띄어 읽기 연습", target_sentence, clean_spoken_2, False, err_type, hint_used=st.session_state.show_slash_hint, tts_used=st.session_state.k2_tts_used)
                                    
                                    st.session_state.show_slash_hint = True
                                    if "아버지가" in clean_target_2 and "가방에" in clean_spoken_2:
                                        st.error("💡 아뿔싸! 아버지가 '가방'에 들어가셨네요. 의미단위(`/`) 표시가 있는 곳에서 끊어 다시 읽어볼까요?")
                                    elif unnatural_mid_pause:
                                        st.warning(f"💡 낱말 중간에 멈춤이 길어서 의미단위가 끊어졌어요! **{slashed_sentence}** 처럼 빗금(`/`) 표시된 곳에서만 쉬며 다시 읽어볼까요?")
                                    elif "".join(spoken_words) == "".join(target_words):
                                        st.warning(f"💡 띄어 읽는 위치가 달라졌어요! **{slashed_sentence}** 처럼 빗금(`/`)이 있는 곳에서 숨을 고르며 다시 읽어볼까요?")
                                    else:
                                        st.warning(f"💡 글자가 빠졌거나 이어져서 다른 말처럼 들렸어요. **{slashed_sentence}** 표시를 보며 다시 읽어볼까요?")
                                    
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.warning("⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 상태를 확인해 주세요!")
                                else:
                                    st.error(f"❌ 시스템 오류가 발생했습니다: {e}")

                    st.write("")
                    if st.button("🔄 다른 문장으로 바꾸기", key="skip_sentence_btn"):
                        st.session_state.k2_target = generate_sentence(st.session_state.k2_stage, exclude_sentence=target_sentence)
                        st.session_state.show_slash_hint = False
                        st.session_state.k2_tts_used = False
                        st.session_state.k2_q_count += 1
                        st.rerun()

            # ------------------------------------------
            # [국어 3] 긴 글 읽기 연습 (1단계: 짧은 문단 / 2단계: 긴 문단)
            # ------------------------------------------
            elif korean_choice == "3. 긴 글 읽기 연습":
                st.subheader("3. 긴 글 읽기 연습")
                
                para_options = [
                    "1단계: 짧은 문단",
                    "2단계: 긴 문단"
                ]
                selected_para_label = st.radio(
                    "연습할 글의 길이를 선택하세요:",
                    para_options,
                    index=st.session_state.k3_stage - 1,
                    horizontal=True
                )
                selected_para_stage = 1 if selected_para_label == para_options[0] else 2
                
                if selected_para_stage != st.session_state.k3_stage:
                    st.session_state.k3_stage = selected_para_stage
                    st.session_state.k3_target = generate_paragraph(selected_para_stage)
                    st.session_state.k3_solved = False
                    st.session_state.k3_last_spoken = ""
                    st.session_state.k3_last_acc = 0.0
                    st.session_state.k3_show_guide = False
                    st.session_state.k3_tts_used = False
                    st.session_state.k3_q_count += 1
                    st.rerun()
                
                para_item = st.session_state.k3_target
                sentences = para_item["sentences"]
                full_paragraph = " ".join(sentences)
                
                st.caption(f"📚 관련 단원: **{para_item['unit']}** ({len(sentences)}문장)")
                st.write("의미단위(`/`)와 문장 끝(`.`, `!`)에서 숨을 고르며 글의 내용을 생각하면서 읽어보자!")
                
                if st.session_state.k3_show_guide:
                    guided_lines = "<br>".join([f"<b>{idx+1}.</b> {format_slash_hint(s)}" for idx, s in enumerate(sentences)])
                    st.markdown(
                        f"<div style='background-color: #FFF9EB; border: 2px solid #F59E0B; border-radius: 16px; padding: 24px; font-size: 24px; line-height: 1.9; color: #1E293B; margin: 12px 0;'>"
                        f"<div style='font-size: 14px; font-weight: 700; color: #B45309; margin-bottom: 8px;'>✂️ 문장별 의미단위(/) 끊어 읽기 표시</div>"
                        f"{guided_lines}</div>",
                        unsafe_allow_html=True
                    )
                else:
                    st.markdown(
                        f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 24px; font-size: 25px; line-height: 1.9; color: #0F172A; margin: 12px 0;'>&nbsp;&nbsp;{full_paragraph}</div>",
                        unsafe_allow_html=True
                    )
                
                btn_c1, btn_c2 = st.columns(2)
                with btn_c1:
                    if st.button("🔊 문단 전체 소리 들어보기", key=f"k3_tts_btn_{st.session_state.k3_q_count}", use_container_width=True):
                        st.session_state.k3_tts_used = True
                        play_tts_audio(full_paragraph, speed=0.82)
                with btn_c2:
                    guide_label = "📖 원래 문단 모양으로 보기" if st.session_state.k3_show_guide else "✂️ 의미단위(/) 끊어 읽기 표시 보기"
                    if st.button(guide_label, key=f"k3_guide_btn_{st.session_state.k3_q_count}", use_container_width=True):
                        st.session_state.k3_show_guide = not st.session_state.k3_show_guide
                        st.rerun()
                
                st.write("")
                
                if st.session_state.k3_solved:
                    if st.session_state.k3_last_spoken:
                        st.info(f"🎤 학생이 읽은 내용: **{st.session_state.k3_last_spoken}**")
                    st.balloons()
                    st.success(f"🎉 와, 긴 글을 끝까지 멋지게 읽었어요! (읽기 정확도: **{st.session_state.k3_last_acc}%**)")
                    
                    if st.button("➡️ 다음 글 읽기 연습하기", type="primary", use_container_width=True):
                        st.session_state.k3_target = generate_paragraph(st.session_state.k3_stage, exclude_text=full_paragraph)
                        st.session_state.k3_solved = False
                        st.session_state.k3_last_spoken = ""
                        st.session_state.k3_last_acc = 0.0
                        st.session_state.k3_show_guide = False
                        st.session_state.k3_tts_used = False
                        st.session_state.k3_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 **문단 전체 소리 들어보기**와 **의미단위(/) 끊어 읽기 표시**를 활용하며 천천히 끝까지 읽어보세요!")
                    
                    audio_bytes_3 = render_waveform_mic(key=f"k_mic_3_{st.session_state.k3_q_count}")
                    
                    if audio_bytes_3:
                        st.audio(audio_bytes_3, format="audio/wav")
                        
                        with st.spinner("AI 선생님이 긴 글 읽기를 듣고 분석하고 있어요... 🤖"):
                            audio_file_3 = io.BytesIO(audio_bytes_3)
                            audio_file_3.name = "record_3.wav"
                            
                            try:
                                transcript_3 = client.audio.transcriptions.create(
                                    model="whisper-1",
                                    file=audio_file_3,
                                    language="ko",
                                    prompt="초등학교 1, 2학년 어린이가 짧은 이야기를 소리 내어 읽는 음성입니다."
                                )
                                
                                spoken_text_3 = transcript_3.text.strip()
                                st.info(f"🎤 학생이 읽은 내용: **{spoken_text_3}**")
                                
                                acc, missed_words = evaluate_paragraph_reading(sentences, spoken_text_3)
                                summary_q = f"[{para_item['unit']}] {sentences[0]} 외 {len(sentences)-1}문장"
                                
                                if acc >= 85.0:
                                    log_attempt(
                                        "국어", "긴 글 읽기 연습", summary_q,
                                        f"정확도 {acc}% ({spoken_text_3[:35]}...)", True, "없음",
                                        hint_used=st.session_state.k3_show_guide, tts_used=st.session_state.k3_tts_used
                                    )
                                    st.session_state.k3_solved = True
                                    st.session_state.k3_last_spoken = spoken_text_3
                                    st.session_state.k3_last_acc = acc
                                    st.rerun()
                                else:
                                    err_label = "긴 글 읽기 유창성·정확도 오류"
                                    log_attempt(
                                        "국어", "긴 글 읽기 연습", summary_q,
                                        f"정확도 {acc}% ({spoken_text_3[:35]}...)", False, err_label,
                                        hint_used=st.session_state.k3_show_guide, tts_used=st.session_state.k3_tts_used
                                    )
                                    st.session_state.k3_show_guide = True
                                    if missed_words:
                                        sample_missed = ", ".join([f"**'{w}'**" for w in missed_words[:4]])
                                        st.warning(f"💡 읽기 정확도가 **{acc}%**예요. {sample_missed} 부분을 빠뜨리거나 다르게 읽었어요. 위의 **의미단위(/) 끊어 읽기 표시**를 보며 다시 도전해 볼까요?")
                                    else:
                                        st.warning(f"💡 읽기 정확도가 **{acc}%**예요. 위의 **의미단위(/) 끊어 읽기 표시**를 보며 한 문장씩 또박또박 다시 읽어볼까요?")
                                        
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.warning("⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 상태를 확인해 주세요!")
                                else:
                                    st.error(f"❌ 시스템 오류가 발생했습니다: {e}")
                                    
                    st.write("")
                    if st.button("🔄 다른 글로 바꾸기", key="skip_para_btn"):
                        st.session_state.k3_target = generate_paragraph(st.session_state.k3_stage, exclude_text=full_paragraph)
                        st.session_state.k3_show_guide = False
                        st.session_state.k3_tts_used = False
                        st.session_state.k3_q_count += 1
                        st.rerun()

        # ==========================================
        # --- 수학 학습 탭 ---
        # ==========================================
        with tab_math:
            math_choice = st.radio("어떤 연습을 할까요?", ["1. 알맞은 말과 기호 찾기", "2. 차근차근 식 세우기"], horizontal=True)
            st.divider()
            
            # ------------------------------------------
            # [수학 1] 알맞은 말과 기호 찾기 (크기 비교)
            # ------------------------------------------
            if math_choice == "1. 알맞은 말과 기호 찾기":
                st.subheader("1. 알맞은 말과 기호 찾기")
                
                m1_options = [
                    "1단계: 한 자릿수끼리 비교",
                    "2단계: 한 자릿수와 두 자릿수 비교",
                    "3단계: 두 자릿수끼리 비교"
                ]
                selected_m1_label = st.radio(
                    "연습할 수의 크기를 선택하세요:",
                    m1_options,
                    index=st.session_state.m1_stage - 1,
                    horizontal=True
                )
                selected_m1_stage = m1_options.index(selected_m1_label) + 1
                
                if selected_m1_stage != st.session_state.m1_stage:
                    st.session_state.m1_stage = selected_m1_stage
                    st.session_state.m1_pair = generate_compare_numbers(selected_m1_stage)
                    st.session_state.m1_solved = False
                    st.session_state.m1_q_count += 1
                    st.rerun()
                
                st.write("두 숫자의 크기를 비교해 알맞은 말과 기호를 골라보자!")
                
                num_left, num_right = st.session_state.m1_pair
                if num_left > num_right:
                    correct_choice = "크다 (>)"
                elif num_left < num_right:
                    correct_choice = "작다 (<)"
                else:
                    correct_choice = "같다 (=)"
                
                col_a, col_b, col_c = st.columns([1, 2, 1])
                with col_a:
                    st.markdown(f"<h1 style='text-align: center; font-size: 70px;'>{num_left}</h1>", unsafe_allow_html=True)
                with col_b:
                    user_answer = st.selectbox(
                        f"왼쪽 수({num_left})는 오른쪽 수({num_right})보다...",
                        ["선택하세요", "크다 (>)", "작다 (<)", "같다 (=)"],
                        key=f"m1_select_{st.session_state.m1_q_count}"
                    )
                with col_c:
                    st.markdown(f"<h1 style='text-align: center; font-size: 70px;'>{num_right}</h1>", unsafe_allow_html=True)
                
                if st.session_state.m1_solved:
                    st.success(f"🎉 정답이에요! **{num_left}**은(는) **{num_right}**보다 **{correct_choice}**가 맞습니다!")
                    if st.button("➡️ 다음 숫자 비교하기", type="primary", use_container_width=True):
                        st.session_state.m1_pair = generate_compare_numbers(st.session_state.m1_stage, exclude_pair=(num_left, num_right))
                        st.session_state.m1_solved = False
                        st.session_state.m1_q_count += 1
                        st.rerun()
                else:
                    if st.button("정답 확인하기", key="math_btn_1", type="primary"):
                        if user_answer == "선택하세요":
                            st.warning("알맞은 말과 기호를 먼저 선택해 줘.")
                        elif user_answer == correct_choice:
                            log_attempt("수학", "수 크기 비교", f"{num_left} ○ {num_right}", user_answer, True, "없음")
                            st.session_state.m1_solved = True
                            st.rerun()
                        else:
                            if st.session_state.m1_stage == 2:
                                err_label = "자릿수 비교 오류"
                                st.error("💡 아쉽지만 다시 생각해 볼까? **한 자릿수(1~9)**보다 **두 자릿수(10~99)**가 항상 더 커요!")
                            elif st.session_state.m1_stage == 3:
                                if (num_left // 10) != (num_right // 10):
                                    err_label = "십의 자리 비교 오류"
                                    st.error("💡 아쉽지만 다시 생각해 볼까? 두 자릿수는 **십의 자리(앞자리) 숫자**가 큰 쪽이 더 커요!")
                                else:
                                    err_label = "일의 자리 비교 오류"
                                    st.error("💡 십의 자리 숫자가 같네요! 이럴 때는 **일의 자리(뒷자리) 숫자** 크기를 비교해 보세요!")
                            else:
                                err_label = "한 자릿수 크기 비교 오류"
                                st.error("💡 아쉽지만 다시 한번 수의 순서를 떠올리며 비교해 볼까?")
                            
                            log_attempt("수학", "수 크기 비교", f"{num_left} ○ {num_right}", user_answer, False, err_label)
                    
                    st.write("")
                    if st.button("🔄 다른 숫자로 바꾸기", key="skip_m1_btn"):
                        st.session_state.m1_pair = generate_compare_numbers(st.session_state.m1_stage, exclude_pair=(num_left, num_right))
                        st.session_state.m1_q_count += 1
                        st.rerun()
                    
            # ------------------------------------------
            # [수학 2] 차근차근 식 세우기 (문장제 + 그림 힌트)
            # ------------------------------------------
            elif math_choice == "2. 차근차근 식 세우기":
                st.subheader("2. 차근차근 식 세우기")
                
                prob = st.session_state.m2_prob
                q_idx = st.session_state.m2_q_count
                
                st.info(f"📖 **문제:** {prob['text']}")
                
                st.write("문제에 알맞은 숫자와 기호를 넣어 식을 세워보자!")
                col1, col2, col3, col4, col5 = st.columns([2, 2, 2, 1, 2])
                with col1:
                    num1_in = st.text_input("첫 번째 숫자", key=f"m_num1_{q_idx}")
                with col2:
                    op_in = st.selectbox("기호", ["선택", "+", "-"], key=f"m_op_{q_idx}")
                with col3:
                    num2_in = st.text_input("두 번째 숫자", key=f"m_num2_{q_idx}")
                with col4:
                    st.markdown("<h2 style='text-align: center; margin-top: 25px;'>=</h2>", unsafe_allow_html=True)
                with col5:
                    ans_in = st.text_input("정답", key=f"m_ans_{q_idx}")
                
                if not st.session_state.m2_show_hint:
                    if st.button("💡 힌트 보기 (그림으로 알아보기)", key=f"m2_hint_btn_{q_idx}"):
                        st.session_state.m2_show_hint = True
                        st.rerun()
                
                hint_op_in = "선택"
                hint_ans_in = ""
                if st.session_state.m2_show_hint:
                    st.divider()
                    st.markdown("#### 🎨 그림 힌트")
                    st.write("그림의 개수를 직접 세어 보고, **그림 사이의 기호(+, -)**와 **등호(=) 옆 정답**을 채워도 정답으로 인정돼요!")
                    
                    emoji_group_1 = " ".join([prob["e1"]] * prob["n1"])
                    emoji_group_2 = " ".join([prob["e2"]] * prob["n2"])
                    
                    hcol1, hcol2, hcol3, hcol4, hcol5 = st.columns([3, 2, 3, 1, 2])
                    with hcol1:
                        st.markdown(
                            f"<div style='background-color: #FFF8DC; padding: 15px; border-radius: 10px; text-align: center; font-size: 32px;'>{emoji_group_1}</div>",
                            unsafe_allow_html=True
                        )
                    with hcol2:
                        hint_op_in = st.selectbox("기호 선택", ["선택", "+", "-"], key=f"m_hint_op_{q_idx}")
                    with hcol3:
                        st.markdown(
                            f"<div style='background-color: #FFF8DC; padding: 15px; border-radius: 10px; text-align: center; font-size: 32px;'>{emoji_group_2}</div>",
                            unsafe_allow_html=True
                        )
                    with hcol4:
                        st.markdown("<h2 style='text-align: center; margin-top: 15px;'>=</h2>", unsafe_allow_html=True)
                    with hcol5:
                        hint_ans_in = st.text_input("정답 입력", key=f"m_hint_ans_{q_idx}")
                
                st.write("")
                
                if st.session_state.m2_solved:
                    st.balloons()
                    st.success(f"🎉 참 잘했어요! **{prob['n1']} {prob['op']} {prob['n2']} = {prob['ans']}**, 정확하게 풀었네요!")
                    if st.button("➡️ 다음 문제 풀기", type="primary", use_container_width=True):
                        st.session_state.m2_prob = generate_word_problem(exclude_text=prob["text"])
                        st.session_state.m2_show_hint = False
                        st.session_state.m2_solved = False
                        st.session_state.m2_q_count += 1
                        st.rerun()
                
                else:
                    if st.button("정답 확인하기", key="math_btn_2", type="primary"):
                        main_filled = (num1_in.strip() != "" or num2_in.strip() != "" or ans_in.strip() != "" or op_in != "선택")
                        hint_filled = (st.session_state.m2_show_hint and (hint_op_in != "선택" or hint_ans_in.strip() != ""))
                        
                        if not main_filled and not hint_filled:
                            st.warning("빈칸에 숫자와 기호를 먼저 입력해 주세요!")
                        else:
                            is_correct = False
                            feedback_msg = ""
                            err_category = ""
                            recorded_ans = ""
                            
                            if hint_filled:
                                recorded_ans = f"[그림 힌트] {hint_op_in} {hint_ans_in.strip()}"
                                if hint_op_in == "선택" or hint_ans_in.strip() == "":
                                    feedback_msg = "💡 그림 힌트의 **기호(+, -)**와 **정답** 칸을 모두 채워주세요!"
                                elif not hint_ans_in.strip().isdigit():
                                    feedback_msg = "💡 정답 칸에는 숫자만 입력해 주세요!"
                                elif hint_op_in != prob["op"]:
                                    err_category = "연산 기호(+/-) 오류"
                                    if prob["op"] == "+":
                                        feedback_msg = "💡 모두 합하면 몇 개인지 묻는 문제예요. 더하기(+) 기호를 선택해 볼까요?"
                                    else:
                                        feedback_msg = "💡 먹거나 주어서 줄어들거나 차이를 묻는 문제예요. 빼기(-) 기호를 선택해 볼까요?"
                                elif int(hint_ans_in.strip()) != prob["ans"]:
                                    err_category = "수 세기·계산 오류"
                                    feedback_msg = "💡 기호는 정확하게 골랐어요! 위의 그림 개수를 손가락으로 하나씩 짚어가며 다시 세어볼까요?"
                                else:
                                    is_correct = True
                            
                            if not is_correct and main_filled:
                                recorded_ans = f"{num1_in.strip()} {op_in} {num2_in.strip()} = {ans_in.strip()}"
                                if num1_in.strip() == "" or op_in == "선택" or num2_in.strip() == "" or ans_in.strip() == "":
                                    if not feedback_msg:
                                        feedback_msg = "💡 첫 번째 숫자, 기호, 두 번째 숫자, 정답 빈칸을 모두 채워주세요!"
                                elif not (num1_in.strip().isdigit() and num2_in.strip().isdigit() and ans_in.strip().isdigit()):
                                    feedback_msg = "💡 숫자 칸에는 숫자만 입력해 주세요!"
                                else:
                                    u_n1 = int(num1_in.strip())
                                    u_n2 = int(num2_in.strip())
                                    u_ans = int(ans_in.strip())
                                    
                                    nums_ok = ((u_n1 == prob["n1"] and u_n2 == prob["n2"]) or
                                               (prob["op"] == "+" and u_n1 == prob["n2"] and u_n2 == prob["n1"]))
                                    
                                    if not nums_ok:
                                        err_category = "문장제 숫자 추출 오류"
                                        feedback_msg = "💡 문제에 나온 두 숫자를 다시 한번 잘 살펴볼까요? 필요하다면 아래 **'힌트 보기'** 버튼을 눌러보세요!"
                                    elif op_in != prob["op"]:
                                        err_category = "연산 기호(+/-) 오류"
                                        if prob["op"] == "+":
                                            feedback_msg = "💡 숫자는 잘 찾았어요! 모두 합하는 문제이니 **더하기(+)** 기호를 선택해 볼까요?"
                                        else:
                                            feedback_msg = "💡 숫자는 잘 찾았어요! 줄어들거나 차이를 구하는 문제이니 **빼기(-)** 기호를 선택해 볼까요?"
                                    elif u_ans != prob["ans"]:
                                        err_category = "수 세기·계산 오류"
                                        feedback_msg = "💡 식은 아주 잘 세웠어요! 계산 결과만 다시 한번 확인해 볼까요? 아래 **'힌트 보기'**를 누르면 그림으로 세어볼 수 있어요!"
                                    else:
                                        is_correct = True
                            
                            if is_correct:
                                log_attempt("수학", "문장제 식 세우기", prob["text"], recorded_ans, True, "없음", hint_used=st.session_state.m2_show_hint)
                                st.session_state.m2_solved = True
                                st.rerun()
                            else:
                                if err_category:
                                    log_attempt("수학", "문장제 식 세우기", prob["text"], recorded_ans, False, err_category, hint_used=st.session_state.m2_show_hint)
                                st.error(feedback_msg)
                    
                    st.write("")
                    if st.button("🔄 다른 문제로 바꾸기", key="skip_m2_btn"):
                        st.session_state.m2_prob = generate_word_problem(exclude_text=prob["text"])
                        st.session_state.m2_show_hint = False
                        st.session_state.m2_q_count += 1
                        st.rerun()

# ==========================================
# 2. 교사용 화면 (실제 학생 학습 데이터 분석 대시보드)
# ==========================================
elif mode == "교사용":
    top_t1, top_t2 = st.columns([4, 1.2])
    with top_t1:
        st.title("👩‍🏫 교사 대시보드")
        st.write(f"학생용 탭에서 실제로 풀이한 기록을 바탕으로 학년·반·학생별 오류 패턴을 분석합니다. *(기준 시각: 한국 표준시 KST {get_kst_now().strftime('%H:%M')})*")
    with top_t2:
        st.write("")
        if st.button("🗑️ 학습 기록 초기화", use_container_width=True):
            st.session_state.learning_logs = []
            st.rerun()
            
    st.divider()
    
    if len(st.session_state.learning_logs) == 0:
        st.info("📭 아직 저장된 학습 기록이 없습니다. 왼쪽 메뉴에서 **'학생용'**으로 이동해 학생 정보를 입력하고 문제를 풀면 이곳에 실시간으로 기록됩니다.")
    else:
        raw_df = pd.DataFrame(st.session_state.learning_logs)
        
        st.subheader("🔍 대상 학생 필터링")
        f_col1, f_col2, f_col3 = st.columns(3)
        
        with f_col1:
            grade_list = ["전체 학년"] + sorted(raw_df["학년"].unique().tolist())
            selected_grade = st.selectbox("학년 선택", grade_list)
        
        df_after_grade = raw_df if selected_grade == "전체 학년" else raw_df[raw_df["학년"] == selected_grade]
        
        with f_col2:
            class_list = ["전체 반"] + sorted(df_after_grade["반"].unique().tolist())
            selected_class = st.selectbox("반 선택", class_list)
            
        df_after_class = df_after_grade if selected_class == "전체 반" else df_after_grade[df_after_grade["반"] == selected_class]
        
        with f_col3:
            student_list = ["전체 학생"] + sorted(df_after_class["학생 식별"].unique().tolist())
            selected_student = st.selectbox("개별 학생 선택", student_list)
            
        df = df_after_class if selected_student == "전체 학생" else df_after_class[df_after_class["학생 식별"] == selected_student]
        
        st.divider()
        
        target_title = selected_student if selected_student != "전체 학생" else f"{selected_grade} / {selected_class} 전체"
        st.subheader(f"📌 학습 요약 ({target_title})")
        
        total_cnt = len(df)
        correct_cnt = len(df[df["결과"] == "정답"])
        overall_acc = round((correct_cnt / total_cnt) * 100, 1) if total_cnt > 0 else 0.0
        
        kr_df = df[df["영역"] == "국어"]
        kr_acc = round((len(kr_df[kr_df["결과"] == "정답"]) / len(kr_df)) * 100, 1) if len(kr_df) > 0 else 0.0
        
        math_df = df[df["영역"] == "수학"]
        math_acc = round((len(math_df[math_df["결과"] == "정답"]) / len(math_df)) * 100, 1) if len(math_df) > 0 else 0.0
        
        kpi1, kpi2, kpi3, kpi4 = st.columns(4)
        kpi1.metric("총 풀이 문항 수", f"{total_cnt}문항")
        kpi2.metric("전체 정답률", f"{overall_acc}%", f"{correct_cnt}/{total_cnt} 정답")
        kpi3.metric("📖 국어(읽기) 정답률", f"{kr_acc}%", f"총 {len(kr_df)}회 시도")
        kpi4.metric("🧮 수학(연산) 정답률", f"{math_acc}%", f"총 {len(math_df)}회 시도")
        
        st.divider()
        
        if selected_student == "전체 학생":
            st.subheader("🧑‍🎓 학생별 학습 현황 한눈에 보기")
            summary_rows = []
            for (g, c, num, nm), grp in df.groupby(["학년", "반", "번호", "이름"], sort=True):
                tot = len(grp)
                corr = len(grp[grp["결과"] == "정답"])
                acc = f"{round((corr / tot) * 100, 1)}%"
                
                k_grp = grp[grp["영역"] == "국어"]
                k_rate = f"{round((len(k_grp[k_grp['결과'] == '정답']) / len(k_grp)) * 100, 1)}%" if len(k_grp) > 0 else "-"
                
                m_grp = grp[grp["영역"] == "수학"]
                m_rate = f"{round((len(m_grp[m_grp['결과'] == '정답']) / len(m_grp)) * 100, 1)}%" if len(m_grp) > 0 else "-"
                
                errs = grp[grp["결과"] == "오답"]["오류 유형"]
                main_err = errs.value_counts().idxmax() if len(errs) > 0 else "오류 없음"
                hints = len(grp[grp["힌트 사용"] != "미사용"])
                
                summary_rows.append({
                    "학년": g,
                    "반": c,
                    "번호": num,
                    "이름": nm,
                    "총 풀이 수": f"{tot}문항",
                    "전체 정답률": acc,
                    "국어 정답률": k_rate,
                    "수학 정답률": m_rate,
                    "주요 취약 오류": main_err,
                    "도움 기능 활용": f"{hints}회"
                })
            
            summary_df = pd.DataFrame(summary_rows)
            st.dataframe(summary_df, use_container_width=True, hide_index=True)
            st.divider()
        
        st.subheader("📈 영역별 오답 원인 분석")
        chart_col1, chart_col2 = st.columns(2)
        
        with chart_col1:
            st.markdown("#### 📖 국어 (난독증 읽기 오류 패턴)")
            kr_errors = kr_df[kr_df["결과"] == "오답"]
            if len(kr_errors) > 0:
                kr_err_counts = kr_errors["오류 유형"].value_counts().reset_index()
                kr_err_counts.columns = ["오류 유형", "오답 횟수"]
                st.bar_chart(kr_err_counts.set_index("오류 유형"), color="#FF6B6B")
            elif len(kr_df) > 0:
                st.success("🎉 국어 영역에서 발생한 오답이 없습니다!")
            else:
                st.info("국어 풀이 기록이 아직 없습니다.")
                
        with chart_col2:
            st.markdown("#### 🧮 수학 (난산증 수 개념·연산 오류 패턴)")
            math_errors = math_df[math_df["결과"] == "오답"]
            if len(math_errors) > 0:
                math_err_counts = math_errors["오류 유형"].value_counts().reset_index()
                math_err_counts.columns = ["오류 유형", "오답 횟수"]
                st.bar_chart(math_err_counts.set_index("오류 유형"), color="#4D96FF")
            elif len(math_df) > 0:
                st.success("🎉 수학 영역에서 발생한 오답이 없습니다!")
            else:
                st.info("수학 풀이 기록이 아직 없습니다.")
                
        st.divider()
        
        st.subheader("💡 누적 데이터 기반 맞춤형 지도 제안")
        guide_col1, guide_col2 = st.columns(2)
        
        with guide_col1:
            kr_errors = kr_df[kr_df["결과"] == "오답"]
            if len(kr_errors) > 0:
                top_kr_err = kr_errors["오류 유형"].value_counts().idxmax()
                if "자음" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n예사소리(`ㅂ, ㄷ, ㄱ`)와 거센소리(`ㅍ, ㅌ, ㅋ`) 변별에 어려움이 보입니다. 목에 손을 대고 바람이 터지는 느낌을 비교하며 한 글자 낱말을 반복 발음하도록 지도해 주세요.")
                elif "모음" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n입술 모양에 따른 단모음(`ㅗ/ㅜ`, `ㅏ/ㅓ`) 구별이 흔들리고 있습니다. 거울을 보며 입 모양 크기를 과장해 소리 내는 조음 훈련을 권장합니다.")
                elif "받침" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n끝소리(종성)를 탈락시키고 모음으로만 발음하는 경향이 있습니다. 글자 끝에서 혀나 입술을 닫아 소리를 멈추는 연습이 필요합니다.")
                elif "긴 글" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n긴 문장을 연속해 읽을 때 시선 추적이나 호흡 조절이 흔들려 낱말을 건너뛰는 경향이 있습니다. 먼저 **음성 자료 듣기**로 전체 흐름을 익힌 뒤, 의미단위(`/`) 끊어 읽기 표시를 보며 한 문장씩 따라 읽도록 지도해 주세요.")
                else:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n의미단위 경계를 무시하고 붙여 읽거나 어절 중간에서 끊어 읽어 문장 의미 파악에 오류가 발생합니다. 의미단위(`/`) 표시를 켜고 빗금 위치에서만 숨을 고르는 호흡 훈련을 진행해 주세요.")
            elif len(kr_df) > 0:
                st.info("**[국어 지도 안내]** 현재까지 읽기 정확도가 매우 우수합니다. 긴 문단 읽기로 확장해 읽기 유창성을 길러주세요.")
            else:
                st.info("**[국어 지도 안내]** 국어 학습 기록이 쌓이면 맞춤형 지도 방안이 표시됩니다.")
                
        with guide_col2:
            math_errors = math_df[math_df["결과"] == "오답"]
            hint_used_cnt = len(math_df[math_df["힌트 사용"] != "미사용"])
            if len(math_errors) > 0:
                top_math_err = math_errors["오류 유형"].value_counts().idxmax()
                if "자릿수" in top_math_err or "십의 자리" in top_math_err:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n수의 자릿값 개념보다 개별 숫자의 크기(`9 > 1`)만 보고 판단하는 오류가 나타납니다. 십 모형(10개 묶음)과 낱개 모형을 나란히 놓고 비교하는 구체물 활동을 병행해 주세요.")
                elif "연산 기호" in top_math_err:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n문장제 속 상황을 덧셈(`+`)과 뺄셈(`-`) 기호로 연결하는 데 혼동이 있습니다. '모두', '더 왔습니다'와 '먹었습니다', '남은' 같은 핵심 어휘에 동그라미 치며 식을 세우도록 지도해 주세요.")
                else:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n식은 바르게 세웠으나 수 세기 과정에서 일대일 대응 오류가 발생합니다. 현재 그림 힌트를 **{hint_used_cnt}회** 활용했으므로, 화면 속 그림을 하나씩 짚으며 세는 연습을 충분히 제공해 주세요.")
            elif len(math_df) > 0:
                st.info(f"**[수학 지도 안내]** 수 크기 비교 및 문장제 식 세우기를 안정적으로 수행하고 있습니다. (도움 기능 활용: {hint_used_cnt}회)")
            else:
                st.info("**[수학 지도 안내]** 수학 학습 기록이 쌓이면 맞춤형 지도 방안이 표시됩니다.")
                
        st.divider()
        
        st.subheader("📋 상세 풀이 이력")
        
        filter_subj = st.radio("영역별 필터:", ["전체", "국어", "수학"], horizontal=True)
        filtered_df = df if filter_subj == "전체" else df[df["영역"] == filter_subj]
        
        display_cols = ["시간(KST)", "학년", "반", "번호", "이름", "영역", "활동", "문제", "학생 응답", "결과", "오류 유형", "힌트 사용"]
        st.dataframe(filtered_df[display_cols], use_container_width=True, hide_index=True)
        
        csv_data = filtered_df[display_cols].to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 학습 분석 리포트(CSV) 다운로드",
            data=csv_data,
            file_name=f"학습분석리포트_{target_title.replace(' ', '_')}_{get_kst_now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv"
        )
