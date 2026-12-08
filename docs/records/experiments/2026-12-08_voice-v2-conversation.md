# 실험 기록: 한방 v2 음성을 대화처럼 (말 앞뒤 여유 · 이어 말하기 · 끼어들기 · 화면 마이크)

결론: 코드와 가짜 소리 테스트는 통과했다. 실제로 더 잘 알아듣는지는 팀 Intel 노트북에서 측정 도구로 아직 재지 않았다.

- 결과: 부분 성공 (코드 완료, 실물 미확인)
- 날짜: 2026-12-08
- 작성자: (팀원 이름)
- 관련 Issue: 없음 (명세 초안 docs/plan/hanbang-v2/tasks/3.4-voice-conversation.md, 원인 분석은 PR #215 댓글)

## 1. 무엇을 알고 싶었나
v1 은 잘 알아듣는데 v2 는 틀리게 알아듣는다. v2 가 소리 크기(-38 dBFS)로 말을 자르면서 첫소리 · 끝소리를 잘라 먹는지,
그리고 ChatGPT 음성 대화처럼 이어 말하기 · 끼어들기가 오프라인 노트북에서 되는지.
통과 기준: 측정 도구에서 v2 글자 오류율(CER)이 whole(v1 방식)과 5%p 안으로 들어오기.

## 2. 결과

| 조건 | 시도 | 결과 | 기준 |
|---|---|---|---|
| 가짜 소리 테스트 (말 앞 0.3초 · 뒤 0.2초 붙이기) | 5 | 통과 | 통과 |
| 띄어쓴 호출어 "써스 데이" | 3 | 통과 | 통과 |
| 대답 뒤 10초 이어 말하기 | 4 | 통과 | 통과 |
| 말하는 중 "써스데이, ○○" 로 끊기 (Windows 음성 · 미리 만든 소리) | 5 | 통과 | 통과 |
| 화면 마이크 /ws/mic (같은 화면만, 크기 제한) | 7 | 통과 | 통과 |
| 팀 PC 실제 말소리 CER (v2 · padded · whole) | 0 | 아직 안 잼 | whole 과 5%p 안 |

## 3. 잘 안 된 것과 원인
- 실제 마이크 · Whisper 확인을 못 했다. 이 노트북에는 음성 인식 모델이 없다.
- 끼어들기는 기존 규칙("말하는 중 겹친 말은 자기 목소리로 보고 버림")과 부딪친다. 그래서 VoiceLoop 기본은 끄고(barge_in=False), 설정 파일에서만 켰다.
- 화면 마이크는 Chrome · Electron 의 잡음 제거 · 자동 음량을 쓴다. 다만 Thursday 목소리는 Windows 음성으로 따로 나와서 Chrome 의 반향 제거로는 지워지지 않는다. 기본값은 local(노트북 마이크 직접)이다.
- 저장소 전체에 ruff format 을 잘못 돌려 팀 파일 약 20개의 모양이 바뀌었다. 바로 되돌렸고, 지금은 내가 고친 파일만 바뀌어 있다.

## 4. 다음 할 일
- 팀 PC: `spikes/voice_v2_check.py --mic --wake` 로 고치기 전후를 잰다 (padded = 이번에 넣은 앞뒤 여유와 같은 값).
- whole 만 좋으면 앞뒤 여유를 더 늘리거나 Silero VAD 를 쓴다 (모델을 내려받아야 하므로 먼저 묻는다).
- 셋 다 나쁘면 `mic_source: browser` 로 시험한다.
- 팀과 상의: follow_up_s 10초 · barge_in 켬을 기본으로 둘지.

---

## 부록

### 바꾼 설정 (config/hanbang_v2.yaml voice)
| 키 | 값 | 뜻 |
|---|---|---|
| pre_roll_s | 0.3 | 큰 소리 전 작은 첫소리를 앞에 붙임 |
| tail_s | 0.2 | 끝 무음 중 남기는 만큼 |
| follow_up_s | 10.0 | 음성 명령에 대답한 뒤 호출어 없이 듣는 시간 (0 = 끔) |
| barge_in | true | 말하는 중 "써스데이, ○○" 로 끊기 |
| mic_source | local | local · browser |

### 방법

```powershell
.venv\Scripts\python -m pytest -q tests/test_voice_v2.py tests/test_voice_loop_v2.py tests/test_config_v2.py tests/test_speaker_v2.py tests/test_browser_mic.py tests/test_desktop_voice.py tests/test_voice_v2_check.py
```

팀 PC 측정 (사람이 실행):

```powershell
$env:PYTHONUTF8=1; .venv\Scripts\python -X utf8 spikes\voice_v2_check.py --mic --wake --limit 5
```
