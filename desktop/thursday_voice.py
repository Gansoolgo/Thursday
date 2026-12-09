"""앱 목소리를 미리 만들어 둔 Supertonic 음성으로 바꾼다 (런처 전용, 저장소 코드는 안 고침).

- 말할 때: 미리 만든 소리 파일이 있으면 바로 튼다. 없으면 기존 Windows 음성으로 바로 말하고
  문장을 적어 둔다. 말하는 동안에는 소리를 만들지 않는다
  (대답이 늦어지면 "멈춰" 를 못 듣는 시간이 는다).
- 앱을 켤 때: 저장소의 고정 문장과 적어 둔 문장 중 없는 것을 낮은 우선순위로 만든다.
  `<음성 python> thursday_voice.py --make <설정 JSON> <저장소>`

설정(config.json)의 "voice" 를 지우면 기존 음성으로 돌아간다.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

SPOKEN_ENDINGS = ("요.", "요?", "요!")
MAX_MISSES = 500
# 소리 만드는 프로그램에 넘기는 환경 변수 (그 밖의 값, 특히 비밀값은 넘기지 않는다)
PASSTHROUGH = (
    "PATH", "SystemRoot", "SYSTEMROOT", "windir", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA",
)


def options(raw: dict, base_dir: Path) -> dict:
    """설정의 voice 항목을 정리한다. 상대 경로는 설정 파일 폴더 기준."""
    opts = {"name": "F1", "steps": 16, "speed": 1.05, "cache": "voice-cache", **raw}
    for key in ("python", "model", "cache"):
        opts[key] = str((base_dir / opts[key]).resolve())
    for key in ("python", "model"):
        if not Path(opts[key]).exists():
            raise FileNotFoundError(f"voice.{key} 가 없습니다: {opts[key]}")
    return opts


def wav_path(opts: dict, text: str) -> Path:
    key = f"{opts['name']}|{opts['steps']}|{opts['speed']}|{text}"
    return Path(opts["cache"]) / f"{hashlib.sha1(key.encode('utf-8')).hexdigest()[:20]}.wav"


def read_misses(opts: dict) -> list[str]:
    try:
        lines = (Path(opts["cache"]) / "misses.txt").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return [t for t in out if isinstance(t, str)]


def remember(opts: dict, text: str) -> None:
    """다음에 켤 때 만들 문장을 적어 둔다 (로봇이 한 말의 글자만)."""
    seen = read_misses(opts)
    if text in seen:
        return
    folder = Path(opts["cache"])
    folder.mkdir(parents=True, exist_ok=True)
    keep = [*seen, text][-MAX_MISSES:]
    (folder / "misses.txt").write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in keep), encoding="utf-8"
    )


def play_wav(path: Path, cut: threading.Event | None = None) -> None:
    """소리 파일을 끝까지 튼다. cut 이 켜지면 바로 멈춘다 (끼어들기, 작업 3.4)."""
    import wave
    import winsound

    with wave.open(str(path), "rb") as w:
        seconds = w.getnframes() / max(w.getframerate(), 1)
    flags = winsound.SND_FILENAME | winsound.SND_NODEFAULT | winsound.SND_ASYNC
    winsound.PlaySound(str(path), flags)
    if (cut or threading.Event()).wait(seconds + 0.05):
        winsound.PlaySound(None, 0)  # 끊으라고 했다 — 트는 소리를 멈춘다


class CachedVoice:
    """speaker 모양(say · check · last_error)을 그대로 지킨다. say 는 말이 끝날 때까지 기다린다."""

    def __init__(self, base, opts: dict, play=None):
        self.base = base
        self.opts = opts
        self._cut = threading.Event()
        self.play = play or (lambda path: play_wav(path, self._cut))
        self.last_error = ""

    def stop(self):
        """하던 말을 끊는다 (끼어들기, 작업 3.4): 미리 만든 소리와 Windows 음성 둘 다."""
        self._cut.set()
        stop = getattr(self.base, "stop", None)
        if stop is not None:
            stop()

    def say(self, text):
        if not text:
            return True
        self._cut.clear()
        path = wav_path(self.opts, text)
        try:
            if path.is_file():
                self.play(path)
                self.last_error = ""
                return True
            remember(self.opts, text)
        except (OSError, RuntimeError) as error:  # 새 음성이 안 돼도 말은 나가야 한다
            print(f"새 음성 오류, 기존 음성으로 말합니다: {error}", flush=True)
        ok = self.base.say(text)
        self.last_error = self.base.last_error
        return ok

    def check(self):
        ok, info = self.base.check()
        name = f"Supertonic {self.opts['name']}"
        if ok:
            return True, f"{name} (없는 문장은 {info})"
        if any(Path(self.opts["cache"]).glob("*.wav")):
            return True, name
        return ok, info


def install(opts: dict) -> None:
    """저장소의 make_speaker 를 바꿔 끼운다. mock 은 그대로 둔다."""
    from app.hw import speaker as spk

    original = spk.make_speaker

    def make_speaker(kind=None):
        base = original(kind)
        return CachedVoice(base, opts) if isinstance(base, spk.WindowsSpeaker) else base

    spk.make_speaker = make_speaker


def start_maker(opts: dict, repo: str) -> subprocess.Popen:
    folder = Path(opts["cache"])
    folder.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in PASSTHROUGH if k in os.environ}
    flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with (folder / "make.log").open("w", encoding="utf-8") as log:
        return subprocess.Popen(
            [
                opts["python"], "-X", "utf8", "-u", str(Path(__file__)),
                "--make", json.dumps(opts), repo,
            ],
            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=flags,
        )


def fixed_phrases(repo: Path) -> list[str]:
    """저장소 app/core 에 글자 그대로 적힌 말투 문장(…요. …요?)을 모은다.

    값이 끼는 문장(f-문자열)은 여기서 못 만들고, 한 번 말한 뒤에 만든다.
    화면에만 쓰는 문장이 섞여도 소리 파일이 조금 늘 뿐이다.
    """
    found: list[str] = []
    for source in sorted((repo / "app" / "core").rglob("*.py")):
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        joined = [n for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)]
        in_fstring = {id(v) for n in joined for v in n.values}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or id(node) in in_fstring:
                continue
            text = node.value
            if not isinstance(text, str) or not text.endswith(SPOKEN_ENDINGS):
                continue
            if len(text) <= 120 and len(text.splitlines()) == 1 and "가" <= text[0] <= "힣":
                found.append(text)
    return list(dict.fromkeys(found))


def make(opts: dict, repo: str) -> None:
    wanted = dict.fromkeys([*fixed_phrases(Path(repo)), *read_misses(opts)])
    todo = [t for t in wanted if not wav_path(opts, t).is_file()]
    print(f"만들 문장 {len(todo)}개 (전체 {len(wanted)}개)", flush=True)
    if not todo:
        return
    os.environ["SUPERTONIC_CACHE_DIR"] = opts["model"]
    from supertonic import TTS

    tts = TTS(auto_download=False, intra_op_num_threads=4)
    style = tts.get_voice_style(voice_name=opts["name"])
    Path(opts["cache"]).mkdir(parents=True, exist_ok=True)
    for i, text in enumerate(todo, 1):
        path = wav_path(opts, text)
        part = path.with_name(f"{path.stem}.part.wav")
        try:
            wav, _ = tts.synthesize(
                text, voice_style=style, lang="ko", total_steps=opts["steps"], speed=opts["speed"]
            )
            tts.save_audio(wav, str(part))
            part.replace(path)  # 다 쓴 파일만 보이게
            print(f"[{i}/{len(todo)}] {text}", flush=True)
        except Exception as error:  # 한 문장이 안 돼도 나머지는 만든다
            print(f"[{i}/{len(todo)}] 실패: {text} - {type(error).__name__}: {error}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--make":
        raise SystemExit(__doc__)
    make(json.loads(sys.argv[2]), sys.argv[3])
