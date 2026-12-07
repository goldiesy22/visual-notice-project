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
    {"text": "토끼가 당근 9개를 가지고 있었습니다. 4개를 먹었다면 남은
