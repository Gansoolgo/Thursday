"""GenAI 실험 웹의 대화와 자료 수집 화면."""

import hashlib
import io
import subprocess
import time
import wave
from queue import Empty
from uuid import uuid4

import streamlit as st

from spikes import asr
from spikes.genai_session import append_event
from spikes.live_voice import LiveVoice
from spikes.voice_listen import speak_text
from spikes.voice_turn import Listening, VoiceTurn

NEGATIVE = {"아니", "아니요", "취소", "하지 마", "no", "cancel"}
CHAT_SYSTEM = (
    "너는 Thursday의 로컬 대화 도우미다. 사용자가 쓰는 언어로 간결하게 답한다. "
    "장치 상태를 관측하거나 실행했다고 주장하지 않는다. "
    "소마큐브 조각 표기는 V, L, T, Z, A, B, P다. 이 글자에 임의의 풀이나 의미를 만들지 않는다. "
    "정보가 부족하면 모른다고 말한다. 사용자가 준 이름과 숫자는 그대로 유지한다. "
    "로봇 작업 요청에는 작업 계획 화면을 안내한다."
)


def load_whisper(path):
    from openvino_genai import WhisperPipeline

    return WhisperPipeline(str(path), "CPU")


def voice_text(wav, model, language):
    with wave.open(io.BytesIO(wav), "rb") as source:
        if not 0 < source.getnframes() <= source.getframerate() * 15:
            raise ValueError("발화는 15초 이내로 녹음해 주세요.")
        samples, _ = asr.decode_wav(source)
    return recognize(samples, model, language)


def recognize(samples, model, language):
    result = asr.transcribe(load_whisper(model), samples, language=language)
    return result.texts[0].strip() if result.texts else ""


@st.fragment(run_every=0.5)
def poll_microphone():
    device = st.session_state.get("dialog_mic")
    if device:
        device.last_poll = time.monotonic()
        if not device.utterances.empty() or device.stopped.is_set():
            st.rerun()


def dialogue_state():
    ss = st.session_state
    if "dialogue" not in ss:
        ss.dialogue = {"id": uuid4().hex, "messages": [], "input": VoiceTurn(), "pending": None}
    return ss.dialogue


def suspend_voice():
    mic = st.session_state.pop("dialog_mic", None)
    if mic is not None:
        mic.stopped.set()
    dialog = st.session_state.get("dialogue")
    if dialog is not None:
        dialog["input"].reset()
        dialog["pending"] = None


def chat(cfg, planner, root, whisper_dir, plan_view):
    ss = st.session_state
    dialog = dialogue_state()
    turn = dialog["input"]
    device = ss.get("dialog_mic")
    if device is None or device.utterances.empty():
        turn.expire(time.monotonic())
    if turn.state is Listening.WAKE:
        dialog["pending"] = None

    st.caption("호출어: Thursday 또는 써스데이 · 질문 뒤에는 답만 · ‘멈춰’는 호출어 없이")
    save = st.toggle("이 세션의 대화·계획을 로컬에 기록", key="dialog_save")
    speak = st.toggle("질문을 스피커로 읽기", key="dialog_speak")
    whisper_ready = whisper_dir is not None and whisper_dir.is_dir()
    if device and device.stopped.is_set():
        if device.error:
            st.error(f"상시 마이크 중지: {device.error}")
        del ss.dialog_mic
        device = None
    if device is None:
        if st.button("노트북 마이크 상시 대기 시작", disabled=not whisper_ready):
            ss.dialog_mic = LiveVoice()
            ss.dialog_mic.thread.start()
            dialog["capture_after"] = time.monotonic()
            st.rerun()
    else:
        device.last_poll = time.monotonic()
        if st.button("상시 대기 끄기"):
            device.stopped.set()
            del ss.dialog_mic
            turn.reset()
            st.rerun()
        poll_microphone()
    if st.button("대화 새로 시작", key="dialog_reset"):
        if device is not None:
            device.stopped.set()
            del ss.dialog_mic
        del ss.dialogue
        st.rerun()

    for item in dialog["messages"]:
        with st.chat_message(item["role"]):
            st.text(item["text"])
            if item.get("result"):
                with st.expander("처리 과정과 계획 보기"):
                    st.caption("음성 또는 텍스트 → 호출·응답 판별 → 규칙 또는 LLM → 계획 JSON")
                    plan_view(item["result"])

    pending = dialog["pending"]
    audio_key = "dialog_audio_" + (pending["id"] if pending else dialog["id"])
    audio = st.audio_input("마이크로 말하기", key=audio_key, disabled=not whisper_ready)
    language = st.radio("인식 언어", ("ko", "en"), horizontal=True, key="dialog_language")
    text = st.chat_input("Thursday, V 조각 줘", key="dialog_message")
    source = "text"
    times = None
    if device is not None and not text:
        try:
            samples, started_at, finished_at = device.utterances.get_nowait()
        except Empty:
            pass
        else:
            if started_at >= dialog.get("capture_after", 0):
                try:
                    text = recognize(samples, whisper_dir, language)
                    source = "voice"
                    times = started_at, finished_at
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    st.error(f"음성 인식 실패: {error}")
    if audio is not None and not text:
        wav = audio.getvalue()
        digest = hashlib.sha256(wav).hexdigest()
        if dialog.get("last_audio") != digest:
            dialog["last_audio"] = digest
            try:
                with st.spinner("음성을 글로 바꾸는 중…"):
                    text = voice_text(wav, whisper_dir, language)
                source = "voice"
            except (ImportError, OSError, RuntimeError, ValueError, wave.Error) as error:
                st.error(f"음성 인식 실패: {error}")
    if not text:
        return

    now = time.monotonic()
    accepted = turn.accept(text, *(times or (now, now)))
    if accepted is None:
        if turn.state is Listening.COMMAND:
            dialog["messages"].append({"role": "assistant", "text": "네, 말씀해 주세요."})
            st.rerun()
        st.info("호출어를 기다리고 있어요.")
        return

    dialog["messages"].append({"role": "user", "text": text})
    related = pending and accepted.question_id == pending["id"]
    dialog["pending"] = None
    if accepted.stop:
        dialog["capture_after"] = time.monotonic()
        dialog["messages"].append({
            "role": "assistant", "text": "대기 중인 요청을 중단했어요. 이 화면은 로봇팔을 제어하지 않아요.",
        })
        if save:
            append_event(root, dialog["id"], "stop", source=source, text=text)
        st.rerun()
    if related and accepted.text.lower().rstrip(".?!").strip() in NEGATIVE:
        dialog["messages"].append({"role": "assistant", "text": "요청을 취소했어요."})
        if save:
            append_event(root, dialog["id"], "cancel", text=text, question_id=accepted.question_id)
        st.rerun()
    utterance = f"{pending['request']}. {accepted.text}" if related else accepted.text
    try:
        result = planner.plan_once(cfg["engine"], utterance, cfg["mode"])
    except (RuntimeError, ValueError, OSError) as error:
        dialog["messages"].append({"role": "assistant", "text": f"계획을 만들지 못했어요. {error}"})
        st.rerun()
    used = result["route"] in ("llm", "llm→check")
    if not isinstance(result["plan"], dict):
        result["plan"] = None
    result.update(used_model=cfg["model"] if used else None, used_device=cfg["device"] if used else None)
    plan = result["plan"] or {}
    question = plan.get("question") if plan.get("decision") == "ask" else None
    message = question or plan.get("reason") or (
        "검토용 계획을 만들었어요." if plan else "계획을 만들려면 모델을 불러와 주세요."
    )
    question_id = uuid4().hex if question else None
    dialog["messages"].append({"role": "assistant", "text": message, "result": result})
    if save:
        append_event(
            root, dialog["id"], "turn", source=source, text=text, request=utterance,
            reply_to=accepted.question_id, question_id=question_id, result=result,
        )
    if question_id:
        turn.question_started(question_id)
        if speak:
            try:
                speak_text(question)
            except (OSError, subprocess.SubprocessError):
                dialog["messages"].append({"role": "assistant", "text": "스피커 재생에 실패했어요."})
        finished_at = time.monotonic()
        dialog["capture_after"] = finished_at
        turn.question_finished(question_id, finished_at)
        dialog["pending"] = {"id": question_id, "request": utterance}
    st.rerun()
