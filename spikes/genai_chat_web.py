"""GenAI 실험 웹의 대화와 자료 수집 화면."""

import hashlib
import io
import json
import re
import subprocess
import time
import wave
from queue import Empty
from uuid import uuid4

import streamlit as st

from app.vision.backend import llm_converse
from spikes import asr
from spikes import soma_assistant_web as soma
from spikes.genai_session import append_event, collect_file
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


def general_chat(cfg):
    ss = st.session_state
    history = ss.setdefault("general_chat", [])
    st.caption("선택한 로컬 모델과 이어서 대화합니다. 로봇 작업 요청은 ‘작업 계획’을 사용하세요.")
    if history and st.button("새 대화", key="general_reset"):
        history.clear()
        st.rerun()
    for message in history:
        with st.chat_message(message["role"]):
            st.markdown(message["content"], unsafe_allow_html=False)
            if message.get("model"):
                st.caption(f"{message['model']} · {message['device']} · {message['seconds']:.1f}초")
    engine = cfg["engine"]
    if engine is None:
        st.info("왼쪽에서 모델을 선택하고 불러오면 대화를 시작할 수 있어요.")
    question = st.chat_input(
        "예: 소마큐브를 맞추려면 뭐부터 할까?", key="general_message",
        disabled=engine is None, max_chars=1000,
    )
    if not question:
        return
    # 일반 대화는 계획 경로와 기록을 분리하고, 최근 네 차례만 보낸다.
    context = [{"role": "system", "content": CHAT_SYSTEM}]
    context.extend({"role": m["role"], "content": m["content"][:1000]} for m in history[-8:])
    context.append({"role": "user", "content": question})
    started = time.perf_counter()
    try:
        with st.spinner("로컬 모델이 답변을 만드는 중…"):
            answer = llm_converse(engine["pipe"], engine["tok"], context, cfg["max_tok"])
    except (RuntimeError, ValueError, TypeError, OSError) as error:
        st.error(f"일반 대화에 실패했어요. {error}")
        return
    if not answer:
        st.warning("모델이 빈 답변을 반환했어요.")
        return
    history.extend([
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer, "model": cfg["model"],
         "device": cfg["device"], "seconds": time.perf_counter() - started},
    ])
    st.rerun()


@st.cache_resource(max_entries=1)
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


def interpret_soma(engine, text, placed, offer, available):
    context = {
        "confirmed_grid": placed,
        "last_suggestion": offer,
        "available_next_pieces": {piece: soma.PIECES[piece] for piece in available},
        "user_text": text,
    }
    messages = [
        {"role": "system", "content": (
            "소마큐브 조수의 문장 해석기다. 설명 없이 판정 단어 하나만 답한다. "
            "intent는 가능한 조각 ID, recommend(추천 요청), wait(대기 요청), clarify(그 외) 중 하나다. "
            "사용자가 시작할 조각이나 쉬운 조각을 골라 달라고 하면 recommend다. "
            "예: ‘손쉬운 쪽으로 시작할까?’ → recommend, ‘잠깐만 기다려 줘’ → wait. "
            "문장만 읽고 조립 완료나 장치 상태를 추정하지 않는다."
        )},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]
    answer = llm_converse(engine["pipe"], engine["tok"], messages, 24).strip().strip("`").strip()
    if re.fullmatch(r"[VLTZABP]|recommend|wait|clarify", answer):
        return answer
    parsed = json.loads(answer)
    return parsed.get("intent") if isinstance(parsed, dict) else None


def chat(cfg, planner, root, whisper_dir, plan_view, soma_source=None):
    ss = st.session_state
    dialog = dialogue_state()
    turn = dialog["input"]
    device = ss.get("dialog_mic")
    if device is None or device.utterances.empty():
        turn.expire(time.monotonic())
    if turn.state is Listening.WAKE:
        dialog["pending"] = None

    cube_mode = st.toggle("소마큐브 조립 상태로 계획하기", key="dialog_soma_mode") if soma_source else False
    if dialog.get("cube_mode", False) != cube_mode:
        turn.reset()
        dialog["pending"] = None
        dialog.pop("soma_text_offer", None)
        dialog["capture_after"] = time.monotonic()
        dialog["cube_mode"] = cube_mode
    cube = soma.assembly_state() if cube_mode else None
    if cube_mode:
        st.caption(f"글 입력은 호출어 없이 · 검증된 해답 사용 · 사람이 확인한 조각 {len(cube['placed'])}/7")
        with st.expander("카메라 관측 모의 입력"):
            st.caption("대화창에 ‘관측 B [[0,0,0], [1,0,0], [1,1,0], [1,0,1]]’ 형식으로 입력하세요. 좌표 0은 첫 칸이에요.")

    st.caption("호출어: Thursday 또는 써스데이 · 질문 뒤에는 답만 · ‘멈춰’는 호출어 없이")
    save = st.toggle("이 세션의 대화·계획을 로컬에 기록", key="dialog_save")
    speak = st.toggle("질문을 스피커로 읽기", key="dialog_speak")
    if device and device.stopped.is_set():
        if device.error:
            st.error(f"상시 마이크 중지: {device.error}")
        del ss.dialog_mic
        device = None
    if device is None:
        if st.button("노트북 마이크 상시 대기 시작", disabled=not whisper_dir.is_dir()):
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
            if item.get("soma_route"):
                st.caption(item["soma_route"])
            if item.get("soma_offer"):
                soma.show_layers(item["soma_placed"], item["soma_offer"])
            if item.get("result"):
                with st.expander("처리 과정과 계획 보기"):
                    st.caption("음성 또는 텍스트 → 호출·응답 판별 → 규칙 또는 LLM → 계획 JSON")
                    plan_view(item["result"])

    pending = dialog["pending"]
    audio_key = "dialog_audio_" + (pending["id"] if pending else dialog["id"])
    audio = st.audio_input("마이크로 말하기", key=audio_key)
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
    addressed = text
    if cube_mode and source == "text" and turn.state is Listening.WAKE and not re.match(
        r"^(thursday|써스데이)(?=$|[\s,.!?])", text.strip(), re.IGNORECASE,
    ):
        addressed = f"Thursday, {text}"
    accepted = turn.accept(addressed, *(times or (now, now)))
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
        if cube_mode:
            cube["waiting"] = True
            dialog.pop("soma_text_offer", None)
        dialog["capture_after"] = time.monotonic()
        dialog["messages"].append({
            "role": "assistant", "text": "대기 중인 요청을 중단했어요. 이 화면은 로봇팔을 제어하지 않아요.",
        })
        if save:
            append_event(root, dialog["id"], "stop", source=source, text=text)
        st.rerun()
    if related and accepted.text.lower().rstrip(".?!").strip() in NEGATIVE:
        if cube_mode:
            dialog.pop("soma_text_offer", None)
        dialog["messages"].append({"role": "assistant", "text": "요청을 취소했어요."})
        if save:
            append_event(root, dialog["id"], "cancel", text=text, question_id=accepted.question_id)
        st.rerun()
    if cube_mode:
        previous = (pending if related else dialog.get("soma_text_offer") if source == "text" else None) or {}
        offer = previous.get("soma_offer") if previous.get("soma_placed") == cube["placed"] else None
        route = "문장 규칙 + 조립 상태 + 해답 조회"

        def interpret(request, placed, previous, available):
            nonlocal route
            route = "로컬 LLM으로 문장 해석 + 조립 상태 + 해답 조회"
            try:
                return interpret_soma(cfg["engine"], request, placed, previous, available)
            except (OSError, RuntimeError, TypeError, ValueError):
                route = "로컬 LLM 해석 실패 · 문장 규칙 + 해답 조회"
                return None

        try:
            candidates = soma.load_candidates(soma_source.read_bytes())
            if accepted.text.strip().startswith("관측"):
                route = "모의 관측 + 현재 배치 + 해답 다시 검색"
            message, next_offer = soma.request_step(
                candidates, cube, accepted.text, offer, interpret if cfg.get("engine") else None,
            )
        except (KeyError, TypeError, ValueError, OSError) as error:
            message, next_offer = f"소마큐브 해답을 불러오지 못했어요. {error}", None
        snapshot = list(cube["placed"])
        dialog["messages"].append({
            "role": "assistant", "text": message, "soma_offer": next_offer, "soma_placed": snapshot, "soma_route": route,
        })
        if save:
            append_event(root, dialog["id"], "soma_turn", source=source, text=text,
                         reply=message, placed=snapshot, next_offer=next_offer)
        question_id = uuid4().hex
        turn.question_started(question_id)
        if speak:
            try:
                speak_text(message)
            except (OSError, subprocess.SubprocessError):
                dialog["messages"].append({"role": "assistant", "text": "스피커 재생에 실패했어요."})
        finished_at = time.monotonic()
        dialog["capture_after"] = finished_at
        turn.question_finished(question_id, finished_at)
        dialog["pending"] = {"id": question_id, "soma_offer": next_offer, "soma_placed": snapshot}
        if source == "text":
            dialog["soma_text_offer"] = dialog["pending"]
        else:
            dialog.pop("soma_text_offer", None)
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
        dialog["last_turn"] = append_event(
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


def collect(root):
    dialog = dialogue_state()
    st.caption("사진·영상·로봇 상태 파일을 현재 대화 세션과 연결해 로컬에 보관합니다.")
    category = st.selectbox("자료 종류", ("사진", "영상", "로봇 상태"))
    options = {"사진": ["jpg", "jpeg", "png"], "영상": ["mp4", "webm"], "로봇 상태": ["json", "jsonl", "csv"]}
    item = st.file_uploader("자료 파일", type=options[category], key=f"collect_{category}")
    if item is not None and st.button("세션에 저장", key="collect_save"):
        path = collect_file(root, dialog["id"], item, category, dialog.get("last_turn"))
        st.success(f"저장됨: {path.name}")
    st.code(str(root / dialog["id"]))
